from make_complex import *
from make_variants import multiport_plate
def gear(n,r,x,y,z,h=14):
 # engineering-shaped demonstration teeth, not an involute-design specification
 pts=[]
 for i in range(n):
  a=2*math.pi*i/n
  for phase,rr in [(-.47,r-3.0),(-.28,r+2.7),(.28,r+2.7),(.47,r-3.0)]:
   t=a+phase*2*math.pi/n;pts.append((x+rr*math.cos(t),y+rr*math.sin(t),z))
 g=poly(pts,(0,0,h));g=cut(g,cyl(9,h+2,x,y,z-1),box(x+8,y-2.8,z-1,4,5.6,h+2))
 # bolt circle of lightening bores if sufficient radial wall
 if r>35:g=bolt_circle(g,'z',(x,y,z-1),r*.58,h+2,6,4)
 return g
def assembly():
 # exploded test assembly: faceplate, two gears, shafts, bearings and fasteners; physical spacing for visibility.
 s=[];x1=-45;x2=36
 endplate=box(-108,-70,0,216,140,15)
 for x in [x1,x2]:
  endplate=cut(endplate,cyl(18,17,x,0,-1),cyl(22,5,x,0,11))
 for x in [-91,-53,-15,23,61,91]:
  for y in [-57,57]:endplate=cut(endplate,cyl(4.5,17,x,y,-1),cyl(7.5,6,x,y,10))
 s.append(endplate)
 s.append(gear(30,45,x1,0,29,16))
 s.append(gear(24,35,x2,0,29,16))
 for x in [x1,x2]:
  s.append(ring(18.8,9.3,7,x,0,16.2))
  s.append(ring(17.8,9.3,10,x,0,47))
  s.append(cyl(8.8,35,x,0,23.5))
  s.append(cyl(8.8,21,x,0,59))
 # cover with a large inspection window + bolt holes
 cover=box(-108,-70,80.3,216,140,12)
 cover=cut(cover,box(-79,-42,80,158,84,13))
 for x in [-91,-53,-15,23,61,91]:
  for y in [-57,57]:cover=cut(cover,cyl(4.5,14,x,y,79))
 s.append(cover)
 for x in [-91,-53,-15,23,61,91]:
  for y in [-57,57]:
   s.append(cyl(4.2,9,x,y,94))
   s.append(cyl(6.8,4,x,y,103.2))
 return comp(s)
if __name__=='__main__':
 root=Path('complex_models')
 for name,shape in [('toothed_reducer_assembly',assembly()),('toothed_gear_with_bores',gear(32,48,0,0,0,15))]:
  assert BRepCheck_Analyzer(shape).IsValid()
  BRepMesh_IncrementalMesh(shape,0.12,False,0.16,True).Perform();w=StlAPI_Writer();w.ASCIIMode=False;assert w.Write(shape,str(root/(name+'.stl')))
  sw=STEPControl_Writer();sw.Transfer(shape,STEPControl_AsIs);sw.Write(str(root/(name+'_reference.step')))
  print(name,root.joinpath(name+'.stl').stat().st_size)
