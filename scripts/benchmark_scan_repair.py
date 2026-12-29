"""Controlled scan corruption of five archived CAD-derived NIST meshes.

These are reproducible simulated scan defects on real original geometry,
not measurements of a real scanner. The unmodified STL and original STEP
are retained as independent references; no original input is overwritten.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import trimesh

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import load_and_preprocess

def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def report_json(path):
    try:
        s=path.read_text();return json.JSONDecoder().raw_decode(s[s.index('{'):])[0]
    except (ValueError,OSError):return {}

def fixture(item, source, out):
    raw=trimesh.load_mesh(source,process=True)
    if not raw.is_watertight:raise ValueError(f'original source is open: {source}')
    p=np.asarray(raw.vertices).copy()
    faces=np.asarray(raw.faces)
    diag=float(np.linalg.norm(np.ptp(p,axis=0)))
    rng=np.random.default_rng(8341)
    # Upper bound in millimetres, scaled down for very small CAD parts.
    amplitude=min(.015,diag*.001)
    z=rng.uniform(-amplitude,amplitude,len(p))
    noise=trimesh.Trimesh(p+np.asarray(raw.vertex_normals)*z[:,None],faces,process=False)
    pairs=np.asarray(raw.face_adjacency)
    dot=(raw.face_normals[pairs[:,0]]*raw.face_normals[pairs[:,1]]).sum(axis=1)
    # Prefer a two-triangle planar interior gap, selected by source size,
    # not by the outcome of reconstruction.
    candidates=[]
    for i,j in pairs[dot>.99999]:
        vis=np.unique(faces[[i,j]]);pts=p[vis]
        if len(vis)!=4:continue
        diam=float(np.linalg.norm(pts[:,None]-pts[None,:],axis=2).max())
        if diam>max(.15,min(4.,diag*.1)):continue
        if diam<1e-5:continue
        candidates.append((diam,int(i),int(j)))
    if candidates:
        diam,i,j=max(candidates)
        keep=np.ones(len(faces),bool);keep[[i,j]]=False
        gap=trimesh.Trimesh(p,faces[keep],process=False)
        gap_meta={'removed_source_faces':[i,j],'removed_patch_diameter_mm':diam}
    else:
        # Some CAD exports triangulate an entire broad planar face with
        # only a few long triangles. Subdivide one observed planar
        # triangle by an interior triangular hole; the six retained
        # ring triangles are strictly coplanar with the original.
        planar=np.unique(pairs[dot>.99999])
        if not len(planar):raise ValueError(f'no eligible planar surface: {source}')
        idx=int(planar[np.argmax(raw.area_faces[planar])])
        outer=faces[idx];q=p[outer];mid=q.mean(axis=0)
        full_diam=float(np.linalg.norm(q[:,None]-q[None,:],axis=2).max())
        scale=min(.25,max(.15,min(4.,diag*.1))/full_diam)
        inner=mid+scale*(q-mid)
        vertices=np.vstack((p,inner));ii=np.arange(len(p),len(p)+3)
        ring=[]
        for k in range(3):
            j=(k+1)%3
            ring.extend([(outer[k],outer[j],ii[j]),(outer[k],ii[j],ii[k])])
        keep=np.ones(len(faces),bool);keep[idx]=False
        gap=trimesh.Trimesh(vertices,np.vstack((faces[keep],ring)),process=False)
        diam=scale*full_diam
        gap_meta={'subdivided_source_face':idx,'removed_patch_diameter_mm':diam}
    gap.remove_unreferenced_vertices()
    if gap.is_watertight:raise ValueError('gap fixture unexpectedly watertight')
    for name,mesh,extra in [('noise',noise,{'injected_displacement_mm':float(abs(z).max())}),
                            ('gap',gap,gap_meta)]:
        path=out/f"{item['name']}_{name}.stl";mesh.export(path)
        yield path,{'fixture':name,'source':item['name'],'original_stl_sha256':item['stl_sha256'],
                    'fixture_sha256':sha(path),'source_watertight':bool(mesh.is_watertight),**extra}

def main():
    pa=argparse.ArgumentParser(description=__doc__)
    pa.add_argument('--input-dir',type=Path,required=True)
    pa.add_argument('--out-dir',type=Path,required=True)
    pa.add_argument('--engine-root',type=Path,default=ROOT)
    pa.add_argument('--timeout',type=int,default=180)
    pa.add_argument('--preprocess-only',action='store_true')
    a=pa.parse_args()
    a.input_dir=a.input_dir.resolve();a.out_dir=a.out_dir.resolve()
    a.out_dir.mkdir(parents=True,exist_ok=False)
    rows=[]
    env={**os.environ,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}
    for item in json.loads((a.input_dir/'manifest.json').read_text()):
        source=a.input_dir/(item['name']+'.stl')
        if sha(source)!=item['stl_sha256']:raise ValueError('source checksum mismatch')
        for path,meta in fixture(item,source,a.out_dir):
            row={**meta,'source_unit':'mm','tests':{}}
            for mode in ('raw','explicit_repair'):
                cfg={'fill_holes':False,'enable_denoising':False,'enable_spike_removal':False}
                if mode=='explicit_repair':
                    cfg.update(fill_holes=meta['fixture']=='gap',
                               scan_max_hole_diameter_mm=meta.get('removed_patch_diameter_mm',1)*1.05,
                               enable_denoising=meta['fixture']=='noise',
                               denoise_max_displacement_mm=.03)
                loaded=load_and_preprocess(path,PipelineConfig(input_unit='mm',**cfg))
                result={'preprocessed_watertight':loaded.is_watertight,
                        'preprocess_report':loaded.preprocess_report}
                if not a.preprocess_only:
                    prefix=a.out_dir/(path.stem+'_'+mode)
                    conf=prefix.with_suffix('.config.json');conf.write_text(json.dumps(cfg))
                    log=prefix.with_suffix('.log')
                    cmd=[sys.executable,'-m','mesh2step','convert',str(path),str(prefix.with_suffix('.step')),
                         '--length-unit','mm','--config',str(conf),'--json']
                    try:
                        with log.open('w') as fh:
                            p=subprocess.run(cmd,cwd=a.engine_root,stdout=fh,stderr=subprocess.STDOUT,timeout=a.timeout,env=env)
                        result['returncode']=p.returncode
                        data=report_json(log)
                        result['audit']=data.get('delivery_audit')
                        delivered=prefix.with_suffix('.step')
                        if p.returncode==0 and delivered.is_file():
                            from scripts.run_real_mesh_benchmark import compare_original_cad
                            try:
                                result['original_cad_comparison']=compare_original_cad(
                                    a.input_dir/(item['name']+'.source.step'),delivered)
                            except Exception as exc:
                                result['original_cad_comparison_error']=str(exc)
                    except subprocess.TimeoutExpired:
                        result['timeout']=True
                row['tests'][mode]=result
            rows.append(row)
            (a.out_dir/'results.json').write_text(json.dumps(rows,indent=2,ensure_ascii=False))
            print(path.name,[(k,v['preprocessed_watertight'],(v.get('audit') or {}).get('quality_grade')) for k,v in row['tests'].items()],flush=True)
if __name__=='__main__':main()
