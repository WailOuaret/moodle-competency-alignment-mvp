"""Auditable local CLI for initializing and maintaining an isolated research ledger."""
import argparse,json,sys,os
from pathlib import Path
from .store import Ledger
from .core import digest,resolve_anchor,Anchor

def readj(p):return json.loads(Path(p).read_text(encoding='utf8'))
def main(argv=None):
 ap=argparse.ArgumentParser(prog='aareco-maintenance');sp=ap.add_subparsers(dest='cmd',required=True)
 for cmd in ['init','plan','apply','verify','history','query','replay']:
  q=sp.add_parser(cmd)
  if cmd=='init':q.add_argument('--config',required=True);q.add_argument('--db',required=True)
  elif cmd=='plan':q.add_argument('--db',required=True);q.add_argument('--event',required=True)
  elif cmd=='apply':q.add_argument('--db',required=True);q.add_argument('--event',required=True)
  elif cmd=='verify':q.add_argument('--db',required=True);q.add_argument('--snapshot',required=True)
  elif cmd=='history':q.add_argument('--db',required=True);q.add_argument('--course',required=True)
  elif cmd=='query':q.add_argument('--db',required=True);q.add_argument('--course',required=True);q.add_argument('--competency')
  elif cmd=='replay':q.add_argument('--db',required=True);q.add_argument('--event-log',required=True)
 a=ap.parse_args(argv)
 ro=a.cmd in {'plan','verify','history','query'}
 trust={}
 issuer_key=os.environ.get('AARECO_TRUST_KEY_ROOT')
 if issuer_key:
  try: trust['root']=bytes.fromhex(issuer_key)
  except ValueError: raise SystemExit('AARECO_TRUST_KEY_ROOT must be hex-encoded')
 l=Ledger(a.db,trust_keys=trust,read_only=ro)
 try:
  if a.cmd=='init':
   x=readj(a.config)
   for g in x.get('authorization_grants',[]):l.grant(g['authorization_id'],g['actor'],x['course_id'],g['scope'],granted_by=g['granted_by'],role=g.get('role','course_maintainer'),expires_at=g.get('expires_at'),signature=g['signature'])
   ver=l.initialize(x['course_id'],x['source_hash'],x['catalogue_hash'],x['payload'],actor=x['actor'],authorization_id=x['authorization_id'],scope=x['scope'],evidence=x.get('evidence',[]));out={'status':'COMMITTED','head':ver}
  elif a.cmd=='plan':
   x=readj(a.event);head=l.head(x['course_id']);old=None if not head else l.db.execute('select source_hash,catalogue_hash,payload from snapshots where version_id=?',(head[0],)).fetchone()
   source_changed=bool(old and x['source_hash']!=old['source_hash']);catalogue_changed=bool(old and x['catalogue_hash']!=old['catalogue_hash'])
   inference_required=bool(not old or source_changed or catalogue_changed or x.get('model_changed') or x.get('prompt_changed') or x.get('retrieval_changed'))
   before=l.db.execute('select count(*) from ledger').fetchone()[0];after=l.db.execute('select count(*) from ledger').fetchone()[0]
   out={'status':'PLAN_ONLY','expected_head':x.get('expected_head'),'current_head':head[0] if head else None,'source_changed':source_changed,'catalogue_changed':catalogue_changed,'inference_required':inference_required,'mutated':False,'ledger_rows_before':before,'ledger_rows_after':after}
  elif a.cmd=='apply':
   x=readj(a.event);ver=l.apply_version(x['course_id'],x['expected_head'],x['source_hash'],x['catalogue_hash'],x['payload'],actor=x['actor'],authorization_id=x['authorization_id'],scope=x['scope'],decisions=x.get('decisions',[]),evidence=x.get('evidence',[]));out={'status':'COMMITTED','head':ver}
  elif a.cmd=='verify':
   out=l.verify(a.snapshot)
  elif a.cmd=='history':out={'course_id':a.course,'head':l.head(a.course),'snapshots':l.history(a.course)}
  elif a.cmd=='query':
   head=l.head(a.course)
   if not head:raise ValueError('course not found')
   projection=l.effective_projection(a.course)
   if a.competency:out={'course_id':a.course,'competency_id':a.competency,'active_fragments':projection['reverse'].get(a.competency,[])}
   else:out={'course_id':a.course,**projection}
  elif a.cmd=='replay':
   done=[]
   for x in readj(a.event_log):
    ver=l.apply_version(x['course_id'],x['expected_head'],x['source_hash'],x['catalogue_hash'],x['payload'],actor=x['actor'],authorization_id=x['authorization_id'],scope=x['scope'],decisions=x.get('decisions',[]),evidence=x.get('evidence',[]));done.append(ver)
   out={'status':'REPLAYED','count':len(done),'heads':done}
  print(json.dumps(out,ensure_ascii=False,sort_keys=True,indent=2));return 0
 except Exception as e:
  print(json.dumps({'status':'ERROR','type':type(e).__name__,'message':str(e)}),file=sys.stderr);return 2
 finally:l.close()
if __name__=='__main__':raise SystemExit(main())
