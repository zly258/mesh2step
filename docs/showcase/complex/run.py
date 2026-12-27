"""Reproduce the synthetic complex benchmark; all exported geometry comes from mesh2step."""
from pathlib import Path
import subprocess,sys
here=Path(__file__).resolve().parent
for f in ['make_complex.py','make_variants.py','make_gear_assembly.py','make_pipe_rack.py']:
    subprocess.run([sys.executable,str(here/f)],cwd=here,check=True)
outs=here/'results'
outs.mkdir(exist_ok=True)
for inp in sorted((here/'complex_models').glob('*.stl')):
    args=[sys.executable,'-m','mesh2step','convert',str(inp),str(outs/(inp.stem+'.step')),'--json']
    if inp.stem in {'motor_pump_skid','drive_train_assembly','toothed_reducer_assembly','flanged_process_piping_rack'}:
        args.append('--assembly')
    with (outs/(inp.stem+'.json')).open('w') as log, (outs/(inp.stem+'.err')).open('w') as err:
        try:
            result=subprocess.run(args,cwd=here,stdout=log,stderr=err,timeout=150)
            print(inp.stem,'exit=',result.returncode,flush=True)
        except subprocess.TimeoutExpired:print(inp.stem,'timeout',flush=True)
subprocess.run([sys.executable,str(here/'verify_complex.py')],cwd=here,check=True)
