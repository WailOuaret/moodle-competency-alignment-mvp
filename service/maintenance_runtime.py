"""Persistent AARECO-D bridge for the existing Moodle analysis API.

The plugin's ordinary authenticated analysis request remains the initializer.
Each runtime fragment, retrieved candidate set, parsed result and exact source
anchor is committed to the shared append-only maintenance ledger before the
service returns the result to Moodle.
"""
from __future__ import annotations

import hashlib, json, os, time
from pathlib import Path
from typing import Any

from aareco_maintenance.core import canonical, digest, source_digest
from aareco_maintenance.delta import NodeSpec, NodeState, evaluate_frontier, change_record
from aareco_maintenance.generic_prov import generic_review_subject
from aareco_maintenance.store import Ledger, sign_grant

F2_SHADOW_MODE="corrected-experimental-shadow"

class MaintenanceRuntime:
    ACTOR="moodle-alignment-service"
    ISSUER="aareco-maintenance-root"
    EPOCH="aareco-d-moodle-init-v1"

    def __init__(self, settings, f2_filter=None):
        self.enabled=bool(settings.maintenance_key)
        self.path=Path(settings.maintenance_db) if settings.maintenance_db else None
        self._key=hashlib.sha256(settings.maintenance_key.encode()).digest() if self.enabled else None
        # Corrected F2 is an explicitly named experimental shadow configuration. It never
        # loads the historical (incorrectly keyed) estimator and is off unless configured.
        self.f2=f2_filter
        if self.f2 is None and getattr(settings,'f2_mode','off')==F2_SHADOW_MODE:
            from moodle_competency.f2_rankers import RankerSuite, local_dense_encoders, warm_dense_encoders
            from moodle_competency.f2_runtime import CorrectedF2Filter
            encoders=local_dense_encoders(settings.f2_models_root,settings.f2_device)
            # Live smoke 2026-12-12: lazy BGE load after the LLM was resident hit CUDA OOM on 8 GiB.
            warm_dense_encoders(encoders)
            self.f2=CorrectedF2Filter(settings.f2_model_path,settings.f2_model_sha256,
                                      suite_factory=lambda catalogue:RankerSuite(catalogue,encoders))
        if self.f2 is not None:
            from moodle_competency.f2_runtime import POLICY_VERSION
            self.epoch=self.EPOCH+"+"+POLICY_VERSION
        else:
            self.epoch=self.EPOCH

    def persist(self, request, analysis, response, catalogue, request_id) -> dict[str,str] | None:
        if not self.enabled:return None
        assert self.path is not None and self._key is not None
        self.path.parent.mkdir(parents=True,exist_ok=True)
        trust={self.ISSUER:self._key}
        ledger=Ledger(self.path,trust_keys=trust)
        try:
            resource=request.resource
            source_records={str(x['fragment_id']):str(x.get('text') or '') for x in analysis['fragments']}
            if not source_records or any(not text for text in source_records.values()):
                raise ValueError('runtime fragments are missing exact source text')
            source_root=digest({fid:source_digest(txt) for fid,txt in sorted(source_records.items())})
            catalogue_hash=response.manifest.competency_catalogue_hash.removeprefix('sha256:')
            catalogue_ids=sorted(catalogue.idnumbers)
            group="moodle-resource:"+hashlib.sha256(f"{resource.course_id or ''}\0{resource.resource_id}".encode()).hexdigest()[:32]
            init_scope=f"course:{group}:initialize";maint_scope=f"course:{group}:maintain"
            for auth,scope in (("init:"+group,init_scope),("maint:"+group,maint_scope)):
                if not ledger.db.execute('SELECT 1 FROM authorization_grants WHERE authorization_id=?',(auth,)).fetchone():
                    signature=sign_grant(self._key,auth,self.ACTOR,group,scope,'course_maintainer')
                    ledger.grant(auth,self.ACTOR,group,scope,granted_by=self.ISSUER,signature=signature)

            old_head=ledger.head(group)
            old_payload=None
            if old_head:
                old_row=ledger.db.execute('SELECT payload FROM snapshots WHERE version_id=?',(old_head[0],)).fetchone()
                old_payload=json.loads(old_row[0])
                same_epoch=old_payload.get('maintenance_state',{}).get('policy_epoch')==self.epoch
                if old_row and same_epoch and old_payload.get('source_texts')==source_records and ledger.db.execute(
                    'SELECT catalogue_hash FROM snapshots WHERE version_id=?',(old_head[0],)).fetchone()[0]==catalogue_hash:
                    record=ledger.change_record(old_head[0])
                    return {'status':'COMMITTED','version_id':old_head[0],
                        'change_record_hash':record['record_hash'] if record else '',
                        'idempotent':'true','contract':'aareco-versioned-association-v1'}

            candidates={str(x['fragment_id']):sorted(str(c['idnumber']) for c in x.get('candidates',[]))
                        for x in analysis['retrieval']}
            predictions={str(x['fragment_id']):x for x in analysis['validated_predictions']}
            raw_by_fragment={str(x['fragment_id']):x for x in analysis['raw_responses']}
            if set(candidates)!=set(source_records) or set(predictions)!=set(source_records):
                raise ValueError('retrieval/prediction fragment coverage mismatch')

            f2_records={}
            if self.f2 is not None:
                proposals={};valid={}
                for fid,text in source_records.items():
                    chosen=predictions[fid].get('selected') or []
                    proposals[fid]=sorted({str(row['idnumber']) for row in chosen})
                    valid[fid]={str(row['idnumber']) for row in chosen
                                if any(str(q).strip() and text.find(str(q))>=0 for q in (row.get('evidence') or []))}
                entries={str(x['idnumber']):{'label':str(x['shortname']),'description':str(x['description_text'])}
                         for x in catalogue.records}
                children={}
                for x in catalogue.records:
                    parent=str(x.get('parent_idnumber') or '')
                    if parent in entries:children.setdefault(parent,[]).append(str(x['idnumber']))
                decisions,batch=self.f2.decide(source_records,entries,proposals,valid,children)
                f2_records={fid:d.record(model_sha256=self.f2.model_sha256,threshold=self.f2.model.threshold,tfidf_batch=batch)
                            for fid,d in decisions.items()}
            selections=[];evidence=[];wire_by_fragment={};req_ids=[]
            for fid,text in sorted(source_records.items()):
                sh=source_digest(text);visible=[{'span_id':'source-window','start':0,'end':len(text),'quote':text}]
                selected=predictions[fid].get('selected') or []
                proposal=sorted({str(row['idnumber']) for row in selected})
                filtered=list(f2_records[fid]['selected_ids']) if f2_records else proposal
                request_key=f"{request_id}:{fid}"
                associations=[];ev_for_selection=[]
                for item in selected:
                    cid=str(item['idnumber'])
                    if cid not in candidates[fid]:raise ValueError('predictor selected a competency outside retrieval')
                    for qpos,quote in enumerate(item.get('evidence') or []):
                        quote=str(quote);start=text.find(quote)
                        if not quote.strip() or start<0:raise ValueError('runtime evidence is not an exact source substring')
                        associations.append({'competency_id':cid,'span_ids':['source-window']})
                        ev_for_selection.append((cid,quote,start,start+len(quote),qpos))
                raw=raw_by_fragment.get(fid,{})
                predictor_input=raw.get('predictor_input')
                if not isinstance(predictor_input,dict) or predictor_input.get('fragment_text')!=text:
                    raise ValueError('exact P123 model task input is missing from runtime trace')
                wire={'course_id':group,'resource_id':resource.resource_id,'fragment_id':fid,'source_hash':sh,
                      'source_text':text,'catalogue_hash':catalogue_hash,'candidate_ids':candidates[fid],
                      'visible_spans':visible,'runtime_model':analysis.get('model'),
                      'runtime_backend':analysis.get('backend'),'prompt_version':analysis.get('prompt_version'),
                      'runtime_request_id':request_key,'runtime_catalogue':[
                          {'idnumber':x['idnumber'],'shortname':x['shortname'],'description_text':x['description_text']}
                          for x in catalogue.records if x['idnumber'] in candidates[fid]],
                      'predictor_input':predictor_input,'runtime_temperature':analysis.get('temperature')}
                # Preserve the accepted model response without secrets. Raw provider bodies are
                # retained only if the adapter already redacted them.
                response_body={'associations':associations,'validation':'VALID' if predictions[fid].get('valid') else 'INVALID_FAIL_CLOSED',
                               'runtime_output':raw.get('parsed_response',{})}
                rid,_=ledger.reserve_request(wire,logical_job_id=request_key);ledger.mark_request_sent(rid)
                ledger.finish_request(rid,response_body);req_ids.append(rid);wire_by_fragment[fid]=(rid,visible,sh)
                selection={'course_id':group,'resource_id':resource.resource_id,'fragment_id':fid,
                    'fragment_version':analysis['analysis_id'],'source_hash':sh,'catalogue_hash':catalogue_hash,
                    'candidate_ids':candidates[fid],'proposal_ids':proposal,'selected_ids':filtered,
                    'evidence_ids':[],'policy_version':self.epoch}
                selection['selection_version']=digest({k:v for k,v in selection.items() if k!='evidence_ids'})
                for cid,quote,a,b,qpos in [x for x in ev_for_selection if x[0] in filtered]:
                    eid=hashlib.sha256(f"{selection['selection_version']}\0{rid}\0{cid}\0{a}\0{b}".encode()).hexdigest()
                    evidence.append({'evidence_id':eid,'course_id':group,'resource_id':resource.resource_id,
                        'fragment_id':fid,'competency_id':cid,'selection_version':selection['selection_version'],
                        'source_hash':sh,'request_id':rid,'span_id':'source-window','start':a,'end':b,
                        'quote':quote,'prefix':text[max(0,a-32):a],'suffix':text[b:b+32],'provenance':'MODEL_VISIBLE'})
                    selection['evidence_ids'].append(eid)
                selections.append(selection)

            oldstates={}
            if old_payload:
                for nid,item in old_payload.get('maintenance_state',{}).get('node_states',{}).items():
                    oldstates[nid]=NodeState(item['key'],item['value_hash'],item['value'])
            inputs={};specs=[];funcs={}
            for fid,text in sorted(source_records.items()):
                src='source:'+fid;can='candidate:'+fid;pred='prediction:'+fid;evnode='evidence:'+fid
                inputs[src]={'source_hash':source_digest(text)}
                specs.extend([NodeSpec(src,(),'moodle-source-v1','normalized-fragment-v1'),
                    NodeSpec(can,(src,),'runtime-retrieval-v1','top-k-candidate-ids-v1'),
                    NodeSpec(pred,(src,can),'p123-runtime-initializer-v1',str(analysis.get('prompt_version') or 'unknown')),
                    NodeSpec(evnode,(pred,src)+(('f2:'+fid,) if f2_records else ()),'exact-source-anchor-v1','unicode-codepoint-v1')])
                if f2_records:
                    rec=f2_records[fid]
                    specs.append(NodeSpec('f2:'+fid,(src,can,pred),rec['contract']+'@'+rec['model_sha256'],rec['policy_version']))
                    funcs['f2:'+fid]=lambda d,fid=fid:f2_records[fid]
                funcs[can]=lambda d,fid=fid:{'candidate_ids':candidates[fid]}
                funcs[pred]=lambda d,fid=fid:predictions[fid].get('selected') or []
                funcs[evnode]=lambda d,fid=fid:[x for x in evidence if x['fragment_id']==fid]
            supportnode='support-index';projection='resource-projection'
            deps=tuple('evidence:'+fid for fid in sorted(source_records))
            specs.extend([NodeSpec(supportnode,deps,'support-count-v1','distinct-evidence-v1'),
                NodeSpec(projection,(supportnode,),'visible-projection-v1','qualified-support-v1')])
            funcs[supportnode]=lambda d:{f"{x['fragment_id']}:{x['competency_id']}":sorted(e['evidence_id'] for e in evidence if e['fragment_id']==x['fragment_id'] and e['competency_id']==x['competency_id']) for x in evidence}
            funcs[projection]=lambda d:sorted(d[supportnode])
            subjects={}
            for x in evidence:
                key=f"{x['fragment_id']}:{x['competency_id']}"
                subjects[key]=generic_review_subject(source_hash=x['source_hash'],catalogue_hash=catalogue_hash,
                    candidate_hash=digest(candidates[x['fragment_id']]),evidence_hash=digest([x['evidence_id']]),
                    graph_hash=digest({}),policy_epoch=self.epoch,scope=group)
            # This callback runs after the P123 predictor. Recomputing its node
            # in the durable trace is truthful; it cannot claim a skipped model
            # call just because a previous output hash exists.
            evald=evaluate_frontier(specs,inputs,funcs,{},scope=group,
                old_review_subjects=old_payload.get('maintenance_state',{}).get('review_subjects',{}) if old_payload else {},
                new_review_subjects=subjects,active_decisions=(),policy_epoch=self.epoch)
            traces=[]
            for nid,state in evald.states.items():
                spec=next(x for x in specs if x.node_id==nid)
                traces.append({'trace_id':digest({'version':analysis['analysis_id'],'node':nid,'epoch':self.epoch,'key':state.key}),
                    'node_id':nid,'node_key':state.key,'value_hash':state.value_hash,
                    'implementation_hash':digest(spec.implementation),'config_hash':digest(spec.configuration),
                    'dependencies':list(spec.dependencies),'action':evald.actions[nid],
                    'reason':'EXACT_KEY' if evald.actions[nid]=='REUSE' else 'P123_RESULT_OR_DEPENDENCY_CHANGED',
                    'duration_ns':0,'request_ids':req_ids})
            node_states={n:{'key':s.key,'value_hash':s.value_hash,'value':s.value} for n,s in evald.states.items()}
            support={}
            for item in evidence:
                support.setdefault(f"{item['fragment_id']}:{item['competency_id']}",[]).append(item['evidence_id'])
            support={k:sorted(v) for k,v in sorted(support.items())}
            subjects={}
            for key,ids in support.items():
                fid,cid=key.rsplit(':',1)
                subjects[key]=generic_review_subject(source_hash=source_digest(source_records[fid]),
                    catalogue_hash=catalogue_hash,candidate_hash=digest(candidates[fid]),
                    evidence_hash=digest(ids),graph_hash=digest({}),policy_epoch=self.epoch,scope=group)
            payload={'parent_version':old_head[0] if old_head else None,'source_texts':source_records,
                'catalogue_ids':catalogue_ids,'selections':selections,'visible_spans':[],
                'ontology':{},'node_traces':traces,'request_ids':req_ids,
                'maintenance_state':{'schema':'aareco-maintenance-state-v1','node_states':node_states,
                    'support_groups':support,'review_subjects':subjects,'policy_epoch':self.epoch}}
            scope=f"course:{group}:initialize" if old_head is None else f"course:{group}:maintain"
            auth='init:'+group if old_head is None else 'maint:'+group
            old_sets={f:set(s.get('selected_ids',[])) for f,s in ((x['fragment_id'],x) for x in (old_payload or {}).get('selections',[]))}
            new_sets={s['fragment_id']:set(s['selected_ids']) for s in selections}
            reasons={}
            for fid in sorted(set(old_sets)|set(new_sets)):
                for cid in sorted(old_sets.get(fid,set())|new_sets.get(fid,set())):
                    reasons[f'{fid}:{cid}']=('RETAINED_RECONSIDERED' if cid in old_sets.get(fid,set()) and cid in new_sets.get(fid,set())
                        else 'NEW_PROPOSAL' if cid in new_sets.get(fid,set()) else 'WITHDRAWN_PROPOSAL')
            cert=change_record(scope=f'course:{group}',parent_version=old_head[0] if old_head else None,
                new_version='PENDING',event_hash=digest({'source':source_root,'catalogue':catalogue_hash}),
                frontier=evald.frontier,reasons={},node_hashes={x['node_id']:x['value_hash'] for x in traces},
                policy_epoch=self.epoch,association_reasons=reasons)
            version=(ledger.initialize(group,source_root,catalogue_hash,payload,actor=self.ACTOR,
                    authorization_id=auth,scope=scope,evidence=evidence,change_record=cert)
                if old_head is None else ledger.apply_version(group,old_head[0],source_root,catalogue_hash,payload,
                    actor=self.ACTOR,authorization_id=auth,scope=scope,evidence=evidence,change_record=cert))
            verified=ledger.verify(version)
            if verified['status']!='VERIFIED' or verified['change_record']!='VERIFIED':
                raise RuntimeError('persistent maintenance commit did not verify')
            cert=ledger.change_record(version)
            return {'status':'COMMITTED','version_id':version,'change_record_hash':cert['record_hash'],
                'idempotent':'false','contract':'aareco-versioned-association-v1'}
        finally:
            ledger.close()
