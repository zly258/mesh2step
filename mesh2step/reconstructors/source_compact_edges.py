"""Measured shared line/circular boundary-chain compaction."""
from __future__ import annotations
import numpy as np
from collections import defaultdict

def _edge_key(a,b):
    return (min(int(a),int(b)),max(int(a),int(b)))

def _chain_loops(specs):
    """Partition only boundaries having the exact same adjacent face pair."""
    incidence=defaultdict(list)
    for fi,(_,loops,_) in enumerate(specs):
        for ids,_ in loops:
            for a,b in zip(ids,np.roll(ids,-1)):
                incidence[_edge_key(a,b)].append(fi)
    if any(len(ii)!=2 or ii[0]==ii[1] for ii in incidence.values()):return None
    occurrences=defaultdict(list);face_loops=[]
    for fi,(_,loops,_) in enumerate(specs):
        wires=[]
        for ids,xy in loops:
            ids=np.asarray(ids,dtype=np.int64);xy=np.asarray(xy,float);n=len(ids)
            neighbors=np.array([next(j for j in incidence[_edge_key(a,b)] if j!=fi) for a,b in zip(ids,np.roll(ids,-1))])
            changes=np.flatnonzero(neighbors!=np.roll(neighbors,1))
            if len(changes):
                k=int(changes[0]);ids=np.roll(ids,-k);xy=np.roll(xy,-k,axis=0);neighbors=np.roll(neighbors,-k)
                ends=np.r_[np.flatnonzero(neighbors!=np.roll(neighbors,1)),n]
                starts=ends[:-1];stops=ends[1:]
            else:
                # A completely shared cycle has no junction. Split at two
                # deterministic opposite source vertices in canonical order.
                k=int(np.argmin(ids));ids=np.roll(ids,-k);xy=np.roll(xy,-k,axis=0)
                # Both face orientations use the same two split vertices.
                if int(ids[1])>int(ids[-1]):half=n-n//2
                else:half=n//2
                starts=np.array([0,half]);stops=np.array([half,n])
            wire=[]
            for a,b in zip(starts,stops):
                seq=np.arange(a,b+1)%n;c=ids[seq];uv=xy[seq]
                forward=tuple(map(int,c));back=forward[::-1];key=min(forward,back);rev=forward!=key
                if rev:uv=uv[::-1].copy()
                occurrences[key].append((fi,uv))
                wire.append((key,rev))
            wires.append(wire)
        face_loops.append(wires)
    if any(len(oo)!=2 for oo in occurrences.values()):return None
    return occurrences,face_loops

def build_compact_analytic_shared_faces(specs,vertices,tol,debug=False):
    """Preserve exact source adjacency; compact only independently measured chains."""
    from OCP.BRep import BRep_Builder,BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex,BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeFace
    from OCP.BRepLib import BRepLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.Geom import Geom_Line,Geom_Circle,Geom_CylindricalSurface
    from OCP.Geom2d import Geom2d_BSplineCurve
    from OCP.GeomProjLib import GeomProjLib
    from OCP.gp import gp_Pnt,gp_Dir,gp_Ax2,gp_Pnt2d,gp_Vec2d
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS_Wire
    from ..core.occ_compat import as_edge,as_face
    from .feature_surfaces import _pack_connected_reference_patches
    from ..export.step_audit import audit_shape
    try:
        from OCP.collections import Array1_gp_Pnt2d,Array1_double,Array1_int
    except ImportError:
        from OCP.TColgp import TColgp_Array1OfPnt2d as Array1_gp_Pnt2d
        from OCP.TColStd import TColStd_Array1OfReal as Array1_double,TColStd_Array1OfInteger as Array1_int
    from OCP.TopoDS import TopoDS_Compound
    v=np.asarray(vertices,float);parsed=_chain_loops(specs)
    if parsed is None:return None
    occ,wires=parsed;bb=BRep_Builder();loc=TopLoc_Location();points={};bundles={};all_edges=[]
    counters={"circular_chains":0,"line_chains":0,"raw_edges":0}
    def pv(i,tt=1e-7):
        if i not in points:points[i]=BRepBuilderAPI_MakeVertex(gp_Pnt(*v[i])).Vertex()
        if BRep_Tool.Tolerance_s(points[i])<tt:bb.UpdateVertex(points[i],float(tt))
        return points[i]
    def raw_segment(a,b,occ_uv):
        pa,pb=v[a],v[b];length=float(np.linalg.norm(pb-pa))
        if length<=1e-10:return None
        alpha=np.linspace(0.,1.,9);p3=pa+alpha[:,None]*(pb-pa)
        pcs=[];tmax=1e-6
        for fi,uv in occ_uv:
            surf=specs[fi][0];u0,u1=uv
            puv=u0+alpha[:,None]*(u1-u0)
            on=np.array([surf.Value(float(x),float(y)).Coord() for x,y in puv])
            e=float(np.max(np.linalg.norm(on-p3,axis=1)))
            if not np.isfinite(e) or e+1e-6>tol*.9:return None
            et=min(tol*.9,max(1e-6,2*e+1e-5));tmax=max(tmax,et)
            poles=Array1_gp_Pnt2d(1,2)
            poles.SetValue(1,gp_Pnt2d(*map(float,u0)));poles.SetValue(2,gp_Pnt2d(*map(float,u1)))
            knots=Array1_double(1,2);knots.SetValue(1,0.);knots.SetValue(2,length)
            mult=Array1_int(1,2);mult.SetValue(1,2);mult.SetValue(2,2)
            pc=Geom2d_BSplineCurve(poles,knots,mult,1,False);pcs.append((surf,pc,et))
        maker=BRepBuilderAPI_MakeEdge(pv(a,tmax),pv(b,tmax))
        if not maker.IsDone():return None
        ed=maker.Edge()
        for surf,pc,et in pcs:
            bb.UpdateEdge(ed,pc,surf,loc,et);bb.Range(ed,surf,loc,0.,length)
            bb.UpdateVertex(pv(a),0.,ed,surf,loc,et);bb.UpdateVertex(pv(b),length,ed,surf,loc,et)
        bb.SameParameter(ed,False);bb.SameRange(ed,True);all_edges.append(ed);counters["raw_edges"]+=1
        return ed
    def measured_curve(p):
        n=len(p);d=p[-1]-p[0];length=np.linalg.norm(d)
        if length<=1e-10:return None
        axis=d/length;t=(p-p[0])@axis
        precision=min(.0002,tol*.02)
        if np.min(np.diff(t))>0 and np.max(np.linalg.norm(p-(p[0]+t[:,None]*axis),axis=1))<precision:
            return Geom_Line(gp_Pnt(*p[0]),gp_Dir(*axis)),t,"line"
        if n<6:return None
        center=p.mean(0);q=p-center;_,_,vt=np.linalg.svd(q,full_matrices=False)
        if np.max(np.abs(q@vt[-1]))>precision:return None
        x,y=vt[:2];xy=q@np.column_stack((x,y));A=np.c_[2*xy,np.ones(n)]
        sol=np.linalg.lstsq(A,np.einsum('ij,ij->i',xy,xy),rcond=None)[0]
        c=center+sol[0]*x+sol[1]*y
        phi=p-c;norm=vt[-1];rad=phi-np.outer(phi@norm,norm);r=np.linalg.norm(rad,axis=1);radius=float(r.mean())
        if radius<=0 or np.max(np.abs(r-radius))>precision:return None
        x=rad[0]/r[0];y=np.cross(norm,x);t=np.unwrap(np.arctan2(rad@y,rad@x))
        if t[-1]<0:norm=-norm;y=-y;t=-t
        if (np.min(np.diff(t))<=1e-8 or t[-1]<.1 or t[-1]>2*np.pi-1e-5 or np.max(np.diff(t))>.7):return None
        return Geom_Circle(gp_Ax2(gp_Pnt(*c),gp_Dir(*norm),gp_Dir(*x)),radius),t,"circle"
    def compact(chain,oo):
        if len(chain)<3:return None
        p=v[np.asarray(chain)];re=measured_curve(p)
        if re is None:return None
        curve,ts,kind=re;alpha=np.linspace(0.,1.,7)
        param=(ts[:-1,None]*(1-alpha)+ts[1:,None]*alpha).ravel()
        xyz=(p[:-1,None,:]*(1-alpha[None,:,None])+p[1:,None,:]*alpha[None,:,None]).reshape(-1,3)
        cv=np.array([curve.Value(float(t)).Coord() for t in param])
        if np.max(np.linalg.norm(cv-xyz,axis=1))>tol*.15:return None
        actual_vertices=np.array([curve.Value(float(t)).Coord() for t in ts])
        vertex_error=float(np.linalg.norm(actual_vertices-p,axis=1).max())
        # On each source interval, linear interpolation remainder of a
        # native circle has the conservative r*dtheta²/8 chord bound.
        chord_bound=vertex_error+(float(curve.Radius())*float(np.max(np.diff(ts)**2))/8 if kind=="circle" else 0.)
        if chord_bound>tol*.15:return None
        pcs=[];et=1e-6
        for fi,uv in oo:
            surf=specs[fi][0]
            try:pc=GeomProjLib.Curve2d_s(curve,float(ts[0]),float(ts[-1]),surf,min(.0002,tol*.02))
            except Exception:return None
            if pc is None:return None
            p0=np.array(pc.Value(float(ts[0])).Coord())
            if isinstance(surf,Geom_CylindricalSurface):
                shift=round((uv[0,0]-p0[0])/(2*np.pi))*2*np.pi
                if shift:pc.Translate(gp_Vec2d(float(shift),0.))
            projected=np.array([pc.Value(float(t)).Coord() for t in ts])
            du=projected-uv
            if isinstance(surf,Geom_CylindricalSurface):du[:,0]*=float(surf.Radius())
            if np.linalg.norm(du,axis=1).max()>tol*.15:return None
            try:on=np.array([surf.Value(*pc.Value(float(t)).Coord()).Coord() for t in param])
            except Exception:return None
            r=float(np.max(np.linalg.norm(on-cv,axis=1)))
            if not np.isfinite(r) or r>tol*.15:return None
            et=max(et,2*r+1e-6);pcs.append((surf,pc))
        # Preserve original indexed junction vertices, not proximity welding.
        e0=float(np.linalg.norm(np.asarray(curve.Value(float(ts[0])).Coord())-p[0]))
        e1=float(np.linalg.norm(np.asarray(curve.Value(float(ts[-1])).Coord())-p[-1]))
        et=max(et,2*max(e0,e1)+1e-6)
        if et>tol*.5:return None
        maker=BRepBuilderAPI_MakeEdge(curve,pv(chain[0],et),pv(chain[-1],et),float(ts[0]),float(ts[-1]))
        if not maker.IsDone():return None
        ed=maker.Edge()
        for surf,pc in pcs:
            bb.UpdateEdge(ed,pc,surf,loc,et);bb.Range(ed,surf,loc,float(ts[0]),float(ts[-1]))
            bb.UpdateVertex(pv(chain[0]),float(ts[0]),ed,surf,loc,et);bb.UpdateVertex(pv(chain[-1]),float(ts[-1]),ed,surf,loc,et)
        bb.SameParameter(ed,False);bb.SameRange(ed,True);all_edges.append(ed);counters["circular_chains" if kind=="circle" else "line_chains"]+=1
        return ed
    try:
        for key,oo in occ.items():
            ed=compact(key,oo)
            if ed is not None:
                bundles[key]=[ed];continue
            chain=[]
            for i,(a,b) in enumerate(zip(key[:-1],key[1:])):
                ed=raw_segment(a,b,[(fi,uv[i:i+2]) for fi,uv in oo])
                if ed is None:return None
                chain.append(ed)
            bundles[key]=chain
        if debug:print("CURVE_COMPACTION",counters,"native edges",len(all_edges),flush=True)
        for ed in all_edges:
            BRepLib.SameParameter_s(ed,min(1e-5,tol*.1))
            if BRep_Tool.Tolerance_s(ed)>tol:return None
        if any(BRep_Tool.Tolerance_s(pt)>tol for pt in points.values()):return None
        faces=[]
        for fi,ww in enumerate(wires):
            native=[]
            for loop in ww:
                wire=TopoDS_Wire();bb.MakeWire(wire)
                for key,rev in loop:
                    chain=bundles[key]
                    if rev:
                        for e in chain[::-1]:bb.Add(wire,as_edge(e.Reversed()))
                    else:
                        for e in chain:bb.Add(wire,e)
                wire.Closed(True);native.append(wire)
            surf,_,reverse=specs[fi]
            maker=BRepBuilderAPI_MakeFace(surf,native[0],True)
            if not maker.IsDone():return None
            for hole in native[1:]:maker.Add(hole)
            face=maker.Face()
            if reverse:face=as_face(face.Reversed())
            if not BRepCheck_Analyzer(face).IsValid():
                if debug:print("COMPACT_INVALID_FACE",fi,flush=True)
                return None
            faces.append(face)
        comp=TopoDS_Compound();bb.MakeCompound(comp)
        for part in _pack_connected_reference_patches(faces):bb.Add(comp,part)
        qa=audit_shape(comp)
        if debug:print("COMPACT_ASSEMBLY",qa,flush=True)
        if not qa["brep_valid"] or qa["free_edges"] or qa["nonmanifold_edges"] or qa["num_faces"]!=len(faces):return None
        return faces,qa,counters
    except Exception as exc:
        if debug:print("COMPACT_EXCEPTION",type(exc).__name__,str(exc),flush=True)
        return None
