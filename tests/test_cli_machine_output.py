import json
import subprocess
import sys
import trimesh

def test_convert_stdout_is_one_json_document_even_after_native_flush(tmp_path):
    source=tmp_path/"box.stl";trimesh.creation.box().export(source)
    output=tmp_path/"box.step"
    config=tmp_path/"config.json";config.write_text('{"input_unit":"mm"}')
    code=("import os,sys; from mesh2step.cli import main; "
          "sys.argv=['mesh2step',*sys.argv[1:]]; rc=main(); "
          "os.write(1,b'DELAYED NATIVE DIAGNOSTIC\\n'); sys.exit(rc)")
    p=subprocess.run([sys.executable,"-c",code,"convert",str(source),str(output),
                      "--config",str(config),"--json","--stage-progress"],
                      capture_output=True,text=True,timeout=60)
    assert p.returncode==0,p.stderr
    q=json.loads(p.stdout)
    assert q["delivery_audit"]["readable"] and q["quality_grade"]=="A"
    assert "[CONFIG]" in p.stderr and "[STAGE]" in p.stderr
    assert "DELAYED NATIVE DIAGNOSTIC" in p.stderr
    assert "DELAYED NATIVE DIAGNOSTIC" not in p.stdout

def test_assembly_stdout_is_json_without_extra_flag(tmp_path):
    source=tmp_path/"assembly.stl"
    a=trimesh.creation.box();b=a.copy();b.apply_translation([4,0,0])
    trimesh.util.concatenate([a,b]).export(source)
    p=subprocess.run([sys.executable,"-m","mesh2step","convert",str(source),
                      "-o",str(tmp_path/"assembly.step"),"--assembly"],
                      capture_output=True,text=True,timeout=90)
    assert p.returncode==0,p.stderr
    q=json.loads(p.stdout)
    assert q["quality_grade"]=="A"
