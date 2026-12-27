from make_complex import *
from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus
def elbow_xy(radius,ro,ri,center):
 ax=gp_Ax2(gp_Pnt(*center),gp_Dir(0,0,1))
 return cut(BRepPrimAPI_MakeTorus(ax,radius,ro,math.pi/2).Shape(),BRepPrimAPI_MakeTorus(ax,radius,ri,math.pi/2).Shape())
def rack():
 s=[]
 # Base and small separated support beams
 s.extend([box(-250,-250,-8,460,400,8),box(-230,-240,.2,420,12,10),box(-230,128,.2,420,12,10)])
 for x in [-160,0]:
  for y in [-115,115]:
   s.append(box(x-9,y-9,10.3,18,18,291))
  for z,r in [(149,15),(209,20),(279,24)]:
   s.append(box(x-9,-105.8,z-r-12.2,18,211.6,12))
 # second frame supports the incoming leg
 for x in [90,188]:s.append(box(x-8,-210,10.3,16,18,291))
 for z,r in [(149,15),(209,20),(279,24)]:s.append(box(98.2,-210,z-r-12.2,81.6,18,12))
 # Three vertically stacked piping routes; realistic hollow pipe runs and bolted flanges
 for z,r in [(149,15),(209,20),(279,24)]:
  # rightward flow along x into quarter-torus at x=100 y=0, ending along y.
  # torus from (cx+R,cy) to (cx,cy+R): pipes enter along y and leave along -x.
  R=70;cx=70;cy=-60
  s.append(ring(r,r-3,170,cx+R,cy-170.2,z,(0,1,0)))
  s.append(elbow_xy(R,r,r-3,(cx,cy,z)))
  s.append(ring(r,r-3,280,cx-280.2,cy+R,z,(1,0,0)))
  # Pipe ends have distinct flanges separated by a small seam
  for x in [-210,-72,69.8]:
   # Split collars around pipe with slight radial clearance, so each is separate mesh component
   flange=ring(r+16,r+.25,9,x,cy+R,z,(1,0,0))
   s.append(bolt_circle(flange,'x',(x-.1,cy+R,z),r+9,9.2,6,2.8))
   for k in range(6):
    t=2*math.pi*k/6
    s.append(cyl(2.6,6,x+9.2,cy+R+(r+9)*math.cos(t),z+(r+9)*math.sin(t),(1,0,0)))
  # aligned vertical-in-plan end flange on incoming straight pipe
  flange=ring(r+16,r+.25,9,cx+R,cy-170.2,z,(0,1,0))
  s.append(bolt_circle(flange,'y',(cx+R,cy-170.3,z),r+9,9.2,6,2.8))
  for k in range(6):
   t=2*math.pi*k/6;s.append(cyl(2.6,6,cx+R+(r+9)*math.cos(t),cy-161.0,z+(r+9)*math.sin(t),(0,1,0)))
 return comp(s)
root=Path('complex_models'); name='flanged_process_piping_rack'; shape=rack();assert BRepCheck_Analyzer(shape).IsValid()
BRepMesh_IncrementalMesh(shape,0.12,False,0.16,True).Perform();w=StlAPI_Writer();w.ASCIIMode=False;assert w.Write(shape,str(root/(name+'.stl')))
sw=STEPControl_Writer();sw.Transfer(shape,STEPControl_AsIs);sw.Write(str(root/(name+'_reference.step')))
print(name,root.joinpath(name+'.stl').stat().st_size)
