from make_complex import *
from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus
def drive_shaft():
 # turned shaft: six coaxial steps, retaining-ring grooves, keyseat, drilled end
 x=-110; a=None
 for r,l in [(15,30),(20,25),(28,18),(33,32),(24,34),(20,23),(12,45)]:
  b=cyl(r,l+.1,x,0,0,(1,0,0)); x+=l
  a=b if a is None else fuse(a,b)
 a=cut(a,cyl(6,45,-111,0,0,(1,0,0)),box(-105,-4,11,24,8,8),box(63,-3,8,24,6,7))
 return a
def multiport_plate():
 # Polygon machined cover, 8 stepped mounting holes and four straight ports
 pts=[(-96,-58,0),(96,-58,0),(108,-46,0),(108,46,0),(96,58,0),(-96,58,0),(-108,46,0),(-108,-46,0)]
 a=poly(pts,(0,0,22))
 for x in [-80,-40,0,40,80]:
  for y in [-39,39]:a=cut(a,cyl(4.5,24,x,y,-1),cyl(8,7,x,y,16))
 for x in [-72,-24,24,72]:a=cut(a,cyl(12,24,x,0,-1),cyl(15,7,x,0,16))
 return a
def coupling():
 a=fuse(cyl(78,13,0,0,0),cyl(56,12,0,0,12),cyl(35,30,0,0,23))
 a=cut(a,cyl(16,56,0,0,-1),cyl(22,8,0,0,46),box(15,-4,-1,7,8,55))
 a=bolt_circle(a,'z',(0,0,-1),65,15,12,4.8)
 a=bolt_circle(a,'z',(0,0,12),46,13,6,3.3)
 return a
def hollow_elbow():
 ax=gp_Ax2(gp_Pnt(0,0,0),gp_Dir(0,0,1))
 a=BRepPrimAPI_MakeTorus(ax,80,22,math.pi/2).Shape()
 b=BRepPrimAPI_MakeTorus(ax,80,17,math.pi/2).Shape()
 return cut(a,b)
def assembly_v2():
 ss=[box(-200,-70,0,400,140,12)]
 for x in [-145,-60,65,130]:
  for y in [-35,23]:ss.append(box(x,y,12.2,26,12,26))
 z=78;x0=-180
 # motor shell, annular separated fin rings, end shields, coupling
 ss.append(cyl(37,127,x0,0,z,(1,0,0)))
 for i in range(10):
  ss.append(ring(46,37.2,4,x0+4+i*12,0,z,(1,0,0)))
 ss.extend([cyl(45,12,-192.2,0,z,(1,0,0)),cyl(43,12,-52.8,0,z,(1,0,0)),cyl(12,43,-40.6,0,z,(1,0,0)),ring(24,12.3,20,-29,0,z,(1,0,0)),box(-139,-20,124.3,55,40,19),box(-140,-21,143.5,57,42,4)])
 # axial drive housings and sleeve, separate annular components
 ss.append(ring(42,12.2,13,-8.8,0,z,(1,0,0)))
 ss.append(ring(57,21,75,4.4,0,z,(1,0,0)))
 for x in [4.5,65.2]:
  ss.append(ring(64,57.2,14,x,0,z,(1,0,0)))
 ss.append(ring(64,21,12,79.6,0,z,(1,0,0)))
 for i in range(10):
  t=i*2*math.pi/10;y=52*math.cos(t);zz=z+52*math.sin(t)
  # discrete bolt heads on end cover, no intersection
  ss.append(cyl(4.7,8,91.8,y,zz,(1,0,0)))
 ss.append(ring(27,21,52,91.8,0,z,(1,0,0)))
 ss.append(ring(46,21,10,144,0,z,(1,0,0)))
 # coupling/ring and second supported drive housing
 for x in [-175,-80,65,145]:
  for y in [-55,55]:ss.append(cyl(7,7,x,y,12.2))
 return comp(ss)
if __name__=='__main__':
 root=Path('complex_models')
 for name,make in [('stepped_drive_shaft',drive_shaft),('multiport_machined_plate',multiport_plate),('precision_coupling',coupling),('hollow_elbow',hollow_elbow),('drive_train_assembly',assembly_v2)]:
  try:
   shape=make();assert BRepCheck_Analyzer(shape).IsValid()
   BRepMesh_IncrementalMesh(shape,0.12,False,0.16,True).Perform()
   w=StlAPI_Writer();w.ASCIIMode=False;assert w.Write(shape,str(root/(name+'.stl')))
   sw=STEPControl_Writer();sw.Transfer(shape,STEPControl_AsIs);sw.Write(str(root/(name+'_reference.step')))
   print('OK',name,root.joinpath(name+'.stl').stat().st_size,flush=True)
  except Exception as e:print('FAIL',name,repr(e),flush=True)
