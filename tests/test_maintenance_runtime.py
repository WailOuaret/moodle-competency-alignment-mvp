from types import SimpleNamespace

from aareco_maintenance.store import Ledger
from service.maintenance_runtime import MaintenanceRuntime


def test_moodle_runtime_initializes_and_reopens_persistent_evidence(tmp_path):
    db=tmp_path/'maintenance.sqlite'
    runtime=MaintenanceRuntime(SimpleNamespace(maintenance_key='test-maintenance-key-that-is-long',maintenance_db=db))
    request=SimpleNamespace(resource=SimpleNamespace(course_id='42',resource_id='moodle:page:7'))
    analysis={
        'analysis_id':'analysis-1','backend':'ollama','model':'fixture-model','prompt_version':'p123-v1',
        'fragments':[{'fragment_id':'fragment-1','text':'A learner sorts values.'}],
        'retrieval':[{'fragment_id':'fragment-1','candidates':[{'idnumber':'cmp1'}]}],
        'validated_predictions':[{'fragment_id':'fragment-1','valid':True,
            'selected':[{'idnumber':'cmp1','evidence':['sorts values']}]}],
        'raw_responses':[{'fragment_id':'fragment-1','parsed_response':{'competencies':[{'idnumber':'cmp1'}]},
            'predictor_input':{'fragment_text':'A learner sorts values.','prompt':'A learner sorts values.'}}],
    }
    response=SimpleNamespace(analysis_id='analysis-1',manifest=SimpleNamespace(competency_catalogue_hash='sha256:catalogue-hash'))
    catalogue=SimpleNamespace(idnumbers={'cmp1'},records=[{'idnumber':'cmp1','shortname':'Sort','description_text':'Sort data'}])
    out=runtime.persist(request,analysis,response,catalogue,'req-1')
    assert out and out['status']=='COMMITTED' and out['idempotent']=='false'
    ledger=Ledger(db,trust_keys={runtime.ISSUER:runtime._key})
    try:
        assert ledger.verify(out['version_id'])['status']=='VERIFIED'
        event=ledger.effective_projection('moodle-resource:'+__import__('hashlib').sha256(b'42\0moodle:page:7').hexdigest()[:32])
        assert event['suggestions_by_fragment']=={'fragment-1':['cmp1']}
        # Machine proposals remain separate from human-authorized Moodle links.
        assert event['reverse']=={}
        assert ledger.db.execute('select count(*) from evidence').fetchone()[0]==1
    finally:ledger.close()
    again=runtime.persist(request,analysis,response,catalogue,'req-2')
    assert again['idempotent']=='true' and again['version_id']==out['version_id']
