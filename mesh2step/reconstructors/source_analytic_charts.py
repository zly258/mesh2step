"""Measured analytic charts joined by original source-index topology."""
from __future__ import annotations
import numpy as np

def _loops_for_chart(vertices,triangles,uv_all,ids,area_sign,tolerance_mm):
    from shapely.geometry import Polygon
    from .organic_surface import _trace_patch_boundary_loops
    loops=_trace_patch_boundary_loops(triangles)
    if loops is None or not loops or len(loops)>32:return None
    if len(set(i for loop in loops for i in loop))!=sum(map(len,loops)):return None
    if area_sign<0:loops=[loop[::-1] for loop in loops]
    ul=[uv_all[np.searchsorted(ids,np.asarray(loop))] for loop in loops]
    signed=np.array([.5*np.sum(xy[:,0]*np.roll(xy[:,1],-1)-xy[:,1]*np.roll(xy[:,0],-1)) for xy in ul])
    outer=np.flatnonzero(signed>1e-12)
    if len(outer)!=1 or np.any(np.abs(signed)<1e-12):return None
    order=[int(outer[0])]+[i for i in range(len(loops)) if i!=outer[0]]
    poly=Polygon(ul[order[0]],holes=[ul[i] for i in order[1:]])
    uv=uv_all[np.searchsorted(ids,triangles)]
    a=uv[:,1]-uv[:,0];b=uv[:,2]-uv[:,0];area=area_sign*(a[:,0]*b[:,1]-a[:,1]*b[:,0])*.5
    if not poly.is_valid or np.any(area<=1e-12) or abs(poly.area-area.sum())>max(1e-7,poly.area*1e-7):return None
    return [(np.asarray(loops[i]),ul[i]) for i in order]

def _plane_spec(v,t,tol):
    from OCP.Geom import Geom_Plane
    from OCP.gp import gp_Ax3,gp_Pnt,gp_Dir
    ids=np.unique(t);q=v[ids];data=v[t];cross=np.cross(data[:,1]-data[:,0],data[:,2]-data[:,0]);nn=np.linalg.norm(cross,axis=1)
    if np.any(nn<1e-12):return None
    normal=cross.sum(0);nl=float(np.linalg.norm(normal))
    if nl<=1e-12:return None
    normal/=nl;center=q.mean(0);d=q-center
    if np.max(np.abs(d@normal))>tol*.8 or np.min(cross@normal/nn)<.4:return None
    u=np.eye(3)[np.argmin(np.abs(normal))];u=np.cross(u,normal);u/=np.linalg.norm(u);vv=np.cross(normal,u)
    uv=d@np.column_stack((u,vv));loops=_loops_for_chart(v,t,uv,ids,1,tol)
    if loops is None:return None
    return Geom_Plane(gp_Ax3(gp_Pnt(*center),gp_Dir(*normal),gp_Dir(*u))),loops,False

def _cylinder_source_bound(uv,xyz,origin,axis,u,v,r,limit,max_depth=12,max_triangles=300000):
    p=np.asarray(uv,float);q=np.asarray(xyz,float);checked=0
    for depth in range(max_depth+1):
        checked+=len(p)
        if checked>max_triangles:return False
        predicted=origin+p[:,:,1,None]*axis+r*(np.cos(p[:,:,0,None])*u+np.sin(p[:,:,0,None])*v)
        err=np.linalg.norm(predicted-q,axis=2).max(1)
        if not np.isfinite(err).all() or np.any(err>limit):return False
        bound=err+.5*r*np.ptp(p[:,:,0],axis=1)**2
        bad=bound>limit
        if not np.any(bad):return True
        p=p[bad];q=q[bad]
        if depth==max_depth or checked+2*len(p)>max_triangles:return False
        edge=np.argmax(np.abs(np.roll(p[:,:,0],-1,axis=1)-p[:,:,0]),axis=1);i=np.arange(len(p))
        a,b,c=p[i,edge],p[i,(edge+1)%3],p[i,(edge+2)%3]
        x,y,z=q[i,edge],q[i,(edge+1)%3],q[i,(edge+2)%3]
        mid=(a+b)*.5;mid_xyz=(x+y)*.5
        p=np.concatenate((np.stack((a,mid,c),1),np.stack((mid,b,c),1)))
        q=np.concatenate((np.stack((x,mid_xyz,z),1),np.stack((mid_xyz,y,z),1)))
    return False

def _cylinder_spec(v,t,fit,tol):
    from OCP.Geom import Geom_CylindricalSurface
    from OCP.gp import gp_Ax3,gp_Pnt,gp_Dir
    ids=np.unique(t);q=v[ids];data=v[t]
    axis=np.array(fit["axis"],float);axis_norm=float(np.linalg.norm(axis))
    if not np.isfinite(axis_norm) or axis_norm<=1e-12:return None
    axis/=axis_norm;origin=np.asarray(fit["origin"],float);radius=float(fit["radius"])
    if radius<=0 or not np.isfinite(radius):return None
    d=q-origin;z=d@axis;rad=d-z[:,None]*axis
    nr=np.linalg.norm(rad,axis=1)
    if np.min(nr)<1e-9:return None
    # Source-area midpoint direction establishes an actual non-seam chart.
    cent=data.mean(1)-origin;radc=cent-(cent@axis)[:,None]*axis
    cross=np.cross(data[:,1]-data[:,0],data[:,2]-data[:,0]);nn=np.linalg.norm(cross,axis=1)
    direction=(radc/np.maximum(np.linalg.norm(radc,axis=1),1e-12)[:,None]*nn[:,None]).sum(0)
    if np.linalg.norm(direction)<1e-9:return None
    direction-=float(direction@axis)*axis
    if np.linalg.norm(direction)<1e-9:return None
    u=-direction/np.linalg.norm(direction);vv=np.cross(axis,u)
    theta=np.mod(np.arctan2(rad@vv,rad@u),2*np.pi)
    if np.ptp(theta)>np.pi*1.35:return None
    uv=np.c_[theta,z];triuv=uv[np.searchsorted(ids,t)]
    if np.max(np.ptp(triuv[:,:,0],axis=1))>np.pi/2:return None
    # A cylinder is affine in axial coordinate; the only nonzero second
    # derivative is its angular acceleration, norm r. Taylor interpolation
    # gives a conservative continuous Euclidean chord bound on each source
    # UV triangle. Bisect along the longest angular edge if needed.
    if not _cylinder_source_bound(triuv,data,origin,axis,u,vv,radius,tol*.8):return None
    a=triuv[:,1]-triuv[:,0];b=triuv[:,2]-triuv[:,0];sign=a[:,0]*b[:,1]-a[:,1]*b[:,0]
    if np.any(np.abs(sign)<1e-12):return None
    s=1 if sign.sum()>0 else -1
    loops=_loops_for_chart(v,t,uv,ids,s,tol)
    if loops is None:return None
    return Geom_CylindricalSurface(gp_Ax3(gp_Pnt(*origin),gp_Dir(*axis),gp_Dir(*u)),radius),loops,s<0

def _connected_indices(mesh,ix):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    inv=np.full(len(mesh.faces),-1,np.int64);inv[ix]=np.arange(len(ix))
    a=inv[mesh.face_adjacency];a=a[(a>=0).all(1)]
    graph=coo_matrix((np.ones(len(a)),(a[:,0],a[:,1])),shape=(len(ix),len(ix)))
    n,l=connected_components(graph,directed=False)
    return [ix[l==i] for i in range(n)]

def _cylinder_partition(mesh,ix,fit,tol):
    v=mesh.vertices;t=mesh.faces
    a=_cylinder_spec(v,t[ix],fit,tol)
    if a is not None:return [(ix,a)]
    # Split only whole original triangles on actual source adjacency;
    # no fake cuts or invented seam geometry.
    axis=np.array(fit["axis"],float);axis/=np.linalg.norm(axis);origin=np.asarray(fit["origin"],float)
    radial=v[t[ix]].mean(1)-origin;radial-=np.outer(radial@axis,axis)
    base=np.eye(3)[np.argmin(np.abs(axis))];u=np.cross(axis,base);u/=np.linalg.norm(u);vv=np.cross(axis,u)
    theta=np.mod(np.arctan2(radial@vv,radial@u),2*np.pi)
    for n in (2,4,8):
        result=[]
        label=np.floor(theta*n/(2*np.pi)).astype(int)
        for i in range(n):
            part=ix[label==i]
            if not len(part):continue
            for sub in _connected_indices(mesh,part):
                a=_cylinder_spec(v,t[sub],fit,tol)
                if a is None:break
                result.append((sub,a))
            else:continue
            break
        else:
            if result and np.array_equal(np.sort(np.concatenate([x for x,_ in result])),np.sort(ix)):
                return result
    return None

def build_analytic_charts(mesh,regions,fits,tol=.025,debug=False,compact=False,return_evidence=False):
    from ..core.types import PrimitiveType
    from ..export.step_audit import audit_shape,mesh_source_metrics
    from .organic_surface import _try_share_source_chart_edges
    from .feature_surfaces import _pack_connected_reference_patches
    from ..core.occ_compat import as_shell
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
    from OCP.BRepLib import BRepLib
    v=mesh.vertices;t=mesh.faces;specs=[]
    if not getattr(mesh,"is_watertight",False) or (getattr(mesh,"preprocess_report",None) or {}).get("geometry_repair_applied"):
        return None
    if not 500<=len(t)<=25000 or not 2<=len(regions)<=200:return None
    source=mesh_source_metrics(v,t)
    if not source["is_volume"] or source["components"]!=1:return None
    for r in regions:
        f=fits[r.region_id]
        for ix in _connected_indices(mesh,np.asarray(r.face_indices,dtype=int)):
            if f.ptype==PrimitiveType.PLANE:
                a=_plane_spec(v,t[ix],tol)
                ans=[(ix,a)] if a is not None else None
            elif f.ptype==PrimitiveType.CYLINDER:
                ans=_cylinder_partition(mesh,ix,f.params,tol)
            else:ans=None
            if ans is None:
                if debug:print("CHART_FAIL",r.region_id,f.ptype,len(ix),f.max_error,flush=True)
                return None
            specs+=ans
    if not np.array_equal(np.sort(np.concatenate([i for i,_ in specs])),np.arange(len(t))):return None
    counters=None
    if compact:
        from .source_compact_edges import build_compact_analytic_shared_faces
        q=build_compact_analytic_shared_faces([s for _,s in specs],v,tol,debug)
        if q is None:return None
        faces,info,counters=q
    else:
        q=_try_share_source_chart_edges([s for _,s in specs],np.empty((0,3),int),v,tol)
        if q is None:return None
        faces,info=q
    if debug:print("SHARED",info,flush=True)
    if not info["brep_valid"] or info["free_edges"] or info["nonmanifold_edges"]:return None
    shells=_pack_connected_reference_patches(faces)
    if len(shells)!=1:return None
    solid=BRepBuilderAPI_MakeSolid(as_shell(shells[0])).Solid();BRepLib.OrientClosedSolid_s(solid)
    qa=audit_shape(solid)
    if debug:print("SOLID",qa,flush=True)
    if not qa["is_solid"] or qa["num_solids"]!=1 or qa["free_edges"] or qa["invalid_faces"]:return None
    if np.max(np.abs(np.asarray(qa["bbox_mm"])-np.r_[v.min(0),v.max(0)]))>tol:return None
    if abs(qa["volume_mm3"]-source["volume_mm3"])/source["volume_mm3"]>.01:return None
    evidence={"source_triangle_coverage":len(t),"native_faces":qa["num_faces"],"native_edges":qa["num_edges"],
              "source_chart_count":len(specs),"source_analytic_only":True,"edge_compaction":counters,"pre_export":qa}
    return (solid,evidence) if return_evidence else solid
