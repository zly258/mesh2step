from pathlib import Path
import math,json
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox,BRepPrimAPI_MakeCylinder,BRepPrimAPI_MakeCone,BRepPrimAPI_MakePrism
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse,BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon,BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS_Compound
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.StlAPI import StlAPI_Writer
from OCP.STEPControl import STEPControl_Writer,STEPControl_AsIs
from OCP.gp import gp_Pnt,gp_Dir,gp_Ax2,gp_Vec
def box(x,y,z,a,b,c):return BRepPrimAPI_MakeBox(gp_Pnt(x,y,z),a,b,c).Shape()
def cyl(r,h,x,y,z,d=(0,0,1)):return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x,y,z),gp_Dir(*d)),r,h).Shape()
def cone(r1,r2,h,x,y,z,d=(0,0,1)):return BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(x,y,z),gp_Dir(*d)),r1,r2,h).Shape()
def boolean(a,b,opr):
 op=opr(a,b);op.Build()
 if not op.IsDone():raise RuntimeError(opr)
 try:op.SimplifyResult(True,True)
 except:pass
 return op.Shape()
def fuse(*ss):
 a=ss[0]
 for b in ss[1:]:a=boolean(a,b,BRepAlgoAPI_Fuse)
 return a
def cut(a,*ss):
 for b in ss:a=boolean(a,b,BRepAlgoAPI_Cut)
 return a
def poly(points,vec):
 p=BRepBuilderAPI_MakePolygon()
 for pt in points:p.Add(gp_Pnt(*pt))
 p.Close();f=BRepBuilderAPI_MakeFace(p.Wire()).Face()
 return BRepPrimAPI_MakePrism(f,gp_Vec(*vec)).Shape()
def comp(shapes):
 b=BRep_Builder();c=TopoDS_Compound();b.MakeCompound(c)
 for s in shapes:b.Add(c,s)
 return c
def ring(ro,ri,h,x,y,z,d=(0,0,1)):
 return cut(cyl(ro,h,x,y,z,d),cyl(ri,h,x,y,z,d))
def bolt_circle(a,axis,ctr,r,h,n,hole):
 x,y,z=ctr
 for k in range(n):
  t=2*math.pi*k/n
  if axis=='x':p=(x,y+r*math.cos(t),z+r*math.sin(t));d=(1,0,0)
  elif axis=='y':p=(x+r*math.cos(t),y,z+r*math.sin(t));d=(0,1,0)
  else:p=(x+r*math.cos(t),y+r*math.sin(t),z);d=(0,0,1)
  a=cut(a,cyl(hole,h,*p,d))
 return a
def bearing():
 a=fuse(box(-100,-65,0,200,130,16),box(-64,-35,14,128,70,42),cyl(45,104,-52,0,61,(1,0,0)),cyl(51,10,-61,0,61,(1,0,0)),cyl(51,10,51,0,61,(1,0,0)))
 # Four tapered web ribs on the saddle, unioned to base/support.
 for x in [-46,36]:
  for side in [-1,1]:
   pts=[(x,side*31,14),(x,side*62,14),(x,side*31,51)]
   a=fuse(a,poly(pts,(10,0,0)))
 # central stepped bearing seats and four counterbored mounting holes
 a=cut(a,cyl(25,124,-62,0,61,(1,0,0)),cyl(31,8,-62,0,61,(1,0,0)),cyl(31,8,54,0,61,(1,0,0)))
 for x in [-82,82]:
  for y in [-46,46]:a=cut(a,cyl(5.5,18,x,y,-1),cyl(9,6,x,y,11))
 # four axial mounting holes on each flange
 a=bolt_circle(a,'x',(-62,0,61),40,12,4,4)
 a=bolt_circle(a,'x',(50,0,61),40,12,4,4)
 return a
def manifold():
 pts=[(-85,-42,0),(85,-42,0),(96,-31,0),(96,31,0),(85,42,0),(-85,42,0),(-96,31,0),(-96,-31,0)]
 a=poly(pts,(0,0,60))
 for x in [-68,-23,23,68]:
  a=cut(a,cyl(9,61,x,0,-.5),cyl(16,10,x,0,51))
 for x in [-60,0,60]:
  for y in [-27,27]:a=cut(a,cyl(4.5,62,x,y,-1),cyl(8,8,x,y,53))
 for x in [-60,-20,20,60]:
  a=cut(a,cyl(7,85,x,-43,29,(0,1,0)),cyl(12,8,x,-43,29,(0,1,0)),cyl(12,8,x,35,29,(0,1,0)))
 return a
def valve():
 # Hollow flanged body, three annular bolt patterns, central bonnet connection.
 a=fuse(cyl(34,170,-85,0,0,(1,0,0)),cyl(55,12,-97,0,0,(1,0,0)),cyl(55,12,85,0,0,(1,0,0)),cyl(42,57,0,0,0),cyl(56,13,0,0,56))
 a=cut(a,cyl(23,196,-98,0,0,(1,0,0)),cyl(29,71,0,0,-1))
 a=bolt_circle(a,'x',(-98,0,0),45,14,8,4.5)
 a=bolt_circle(a,'x',(84,0,0),45,14,8,4.5)
 a=bolt_circle(a,'z',(0,0,55),46,15,8,4.5)
 return a
def impeller():
 a=fuse(cyl(74,8,0,0,0),cyl(20,31,0,0,7))
 # curved, backward-swept blades with curved outlines approximated by closely spaced arc vertices
 for k in range(7):
  rot=k*2*math.pi/7
  inner=22;outer=70
  def path(side):
   pts=[]
   for j in range(14):
    q=j/13;r=inner+(outer-inner)*q;theta=rot+0.72*q+side*(0.05+0.045*(1-q))
    pts.append((r*math.cos(theta),r*math.sin(theta),7.8))
   return pts
  a=fuse(a,poly(path(-1)+path(1)[::-1],(0,0,20)))
 a=cut(a,cyl(10,41,0,0,-1),box(8,-2.5,-1,5,5,41))
 return a
def housing_cover():
 # Double-lobed gearbox front plate, two bores, raised bosses and patterned holes.
 a=fuse(cyl(58,13,-43,0,0),cyl(58,13,43,0,0),box(-43,-48,0,86,96,13),
        cyl(36,13,-43,0,12),cyl(36,13,43,0,12))
 a=cut(a,cyl(25,26,-43,0,-.5),cyl(25,26,43,0,-.5),cyl(29,6,-43,0,20),cyl(29,6,43,0,20))
 for x in [-85,-43,0,43,85]:
  for y in [-40,40]:
   # two end groups use within circular footprint
   if abs(x)==85 and abs(y)==40:continue
   a=cut(a,cyl(4.5,15,x,y,-1),cyl(7.5,5,x,y,9))
 for x in [-97,97]:a=cut(a,cyl(4,15,x,0,-1))
 # shallow strengthening rib between bearing bosses
 a=fuse(a,box(-13,-5,12.8,26,10,5))
 return a
def pump_skid():
 # Exploded/floating clearance assembly to avoid shared STL vertices. Mechanical demonstration, not vendor dimensions.
 ss=[]
 ss.append(box(-180,-68,0,360,136,12))
 for x in [-120,90]:
  for y in [-32,20]:ss.append(box(x,y,12.15,30,12,23))
 # motor axis x; cylindrical body and individual cooling rings, end shields, shaft, coupling.
 x0=-155; z=68
 ss.append(cyl(36,118,x0,0,z,(1,0,0)))
 for i in range(9):
  ss.append(ring(44,36.2,4,x0+5+i*12,0,z,(1,0,0)))
 ss.append(cyl(42,12,-167.2,0,z,(1,0,0)))
 ss.append(cyl(42,11,-36.8,0,z,(1,0,0)))
 ss.append(cyl(11,23,-25.6,0,z,(1,0,0)))
 ss.append(ring(22,11.3,22,-17,0,z,(1,0,0)))
 # pump body with flanges and full axial bore, nonoverlapping divided assembly
 body=fuse(cyl(50,69,5.5,0,z,(1,0,0)),box(5.5,-50,z-25,30,100,50),cyl(26,42,45,0,z))
 body=cut(body,cyl(12,71,4.5,0,z,(1,0,0)),cyl(15,43,45,0,z))
 ss.append(body)
 cover=ring(57,12.2,10,74.7,0,z,(1,0,0))
 cover=bolt_circle(cover,'x',(74.5,0,z),47,12,8,4.3)
 ss.append(cover)
 ss.append(ring(34,15.2,10,45,0,z+42.3))
 for i in range(8):
  ang=2*math.pi*i/8;y=47*math.cos(ang);zz=z+47*math.sin(ang)
  ss.append(cyl(4,8,84.9,y,zz,(1,0,0)))
 # suction spool: recessed nozzle and mating flanges; separate
 ss.append(ring(20,12.2,48,85,0,z,(1,0,0)))
 ss.append(ring(34,12.2,8,133.2,0,z,(1,0,0)))
 # terminal box on motor top (stand-off, visible)
 ss.append(box(-118,-18,112.3,46,36,16))
 ss.append(box(-119,-19,128.5,48,38,3))
 # base bolts modeled separately; no penetration into base
 for x in [-155,-105,100,150]:
  for y in [-51,51]:ss.append(cyl(7,7,x,y,12.2))
 return comp(ss)
cases=[('bearing_housing',bearing),('hydraulic_manifold',manifold),('flanged_valve_body',valve),('centrifugal_impeller',impeller),('gearbox_cover',housing_cover),('motor_pump_skid',pump_skid)]
if __name__=='__main__':
 root=Path('complex_models');root.mkdir(exist_ok=True)
 for name,make in cases:
  try:
   shape=make();valid=BRepCheck_Analyzer(shape).IsValid();assert valid
   BRepMesh_IncrementalMesh(shape,0.12,False,0.16,True).Perform()
   w=StlAPI_Writer();w.ASCIIMode=False
   assert w.Write(shape,str(root/(name+'.stl')))
   sw=STEPControl_Writer();sw.Transfer(shape,STEPControl_AsIs);sw.Write(str(root/(name+'_reference.step')))
   print('OK',name,root.joinpath(name+'.stl').stat().st_size,flush=True)
  except Exception as e: print('FAIL',name,repr(e),flush=True)
