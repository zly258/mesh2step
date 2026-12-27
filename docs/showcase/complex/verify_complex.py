import json,csv,math,re
from pathlib import Path
from OCP.STEPControl import STEPControl_Reader
from OCP.IFSelect import IFSelect_RetDone
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_SOLID,TopAbs_FACE
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
def get(s,n):
 a=TopExp_Explorer(s,n);i=0
 while a.More():i+=1;a.Next()
 return i
def read(path):
 r=STEPControl_Reader();assert r.ReadFile(str(path))==IFSelect_RetDone;assert r.TransferRoots();return r.OneShape()
def state(s):
 p=GProp_GProps();vol=getattr(BRepGProp,'VolumeProperties_s',None) or BRepGProp.VolumeProperties;vol(s,p)
 bb=Bnd_Box();add=getattr(BRepBndLib,'Add_s',None) or BRepBndLib.Add;add(s,bb)
 return dict(valid=BRepCheck_Analyzer(s).IsValid(),solids=get(s,TopAbs_SOLID),faces=get(s,TopAbs_FACE),volume=p.Mass(),bbox=tuple(bb.CornerMin().Coord())+tuple(bb.CornerMax().Coord()))
def find_json(path):
 s=path.read_text();p=s.find('{')
 if p<0:return {}
 try:return json.JSONDecoder().raw_decode(s[p:])[0]
 except:return {}
rows=[]
for inp in sorted(Path('complex_models').glob('*.stl')):
 name=inp.stem;out=Path('results')/(name+'.step'); src=state(read(inp.with_name(name+'_reference.step')))
 row=dict(model=name,triangles=(inp.stat().st_size-84)//50,source_faces=src['faces'],source_solids=src['solids'])
 if out.exists():
  st=state(read(out));row.update(valid=st['valid'],output_solids=st['solids'],output_faces=st['faces'],volume_difference_pct=round(abs(st['volume']-src['volume'])/abs(src['volume'])*100,6) if src['volume'] else None,bbox_delta_mm=round(max(abs(a-b) for a,b in zip(src['bbox'],st['bbox'])),6));d=find_json(out.with_suffix('.json'));row.update(elapsed_sec=d.get('elapsed_sec'),rms_mm=d.get('brep_rms_mm'),max_mm=d.get('brep_max_mm'),reported_solid=d.get('is_solid'),report_valid=d.get('brep_valid'))
  if 'assembly_valid' in d:row.update(elapsed_sec=d.get('elapsed_sec'),report_valid=d.get('assembly_valid'),assembly_bodies=d.get('num_bodies'),prototypes=d.get('unique_prototypes'),reuse_ratio=d.get('reuse_ratio'),rms_mm=d.get('brep_rms_mm'),max_mm=d.get('brep_max_mm'))
  print(name,d.keys(),flush=True)
 rows.append(row);print(row,flush=True)
Path('verification.json').write_text(json.dumps(rows,indent=2))
