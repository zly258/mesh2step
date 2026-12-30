"""Continuous proof for partially sampled, source-supported extruded charts.

Unlike a nominal cylinder, the recovered profile follows the measured
triangle chords. Original triangle UV ownership and the continuous source
distance bound are required before building an OCC surface.
"""
from __future__ import annotations
import numpy as np


def _profile_value(s,xy,u):
    return np.stack([np.interp(u,s,xy[:,i]) for i in range(2)],axis=-1)


def _source_chord_error(s,xy,params,tri_xy,*,limit,max_crossings=250000):
    """Exact maximum at vertices of source triangle/profile-cell intersections."""
    err=float(np.max(np.linalg.norm(_profile_value(s,xy,params)-tri_xy,axis=2)))
    if not np.isfinite(err) or err>limit:return None
    crossings=0
    for k in range(3):
        a=params[:,k];b=params[:,(k+1)%3]
        low=np.minimum(a,b);high=np.maximum(a,b)
        starts=np.searchsorted(s,low,side='right');ends=np.searchsorted(s,high,side='left')
        counts=np.maximum(0,ends-starts);crossings+=int(counts.sum())
        if crossings>max_crossings:return None
        for i in np.flatnonzero(counts):
            u=s[starts[i]:ends[i]]
            w=(u-a[i])/(b[i]-a[i])
            q=tri_xy[i,k]+w[:,None]*(tri_xy[i,(k+1)%3]-tri_xy[i,k])
            ee=float(np.max(np.linalg.norm(xy[starts[i]:ends[i]]-q,axis=1)))
            err=max(err,ee)
            if err>limit:return None
    return err


def _bounded_profile(s,xy,eps):
    """Compact C1/C2 spline with a continuous Bernstein error certificate."""
    from scipy.interpolate import BSpline, make_interp_spline
    if eps<=0 or len(s)<4 or np.any(np.diff(s)<=1e-10):return None
    # On each intersection of spline knots and source stations, both
    # source chord and spline are polynomials. Bound their difference
    # by the Bernstein control hull rather than sample values alone.
    def proof(curve):
        k=np.unique(np.r_[s,curve.t]);a=k[:-1];b=k[1:];good=(b>a)
        a=a[good];b=b[good];h=b-a;mid=(a+b)*.5
        jj=np.clip(np.searchsorted(s,mid)-1,0,len(s)-2)
        slope=(xy[jj+1]-xy[jj])/(s[jj+1]-s[jj])[:,None]
        src0=xy[jj]+(a-s[jj])[:,None]*slope
        src1=xy[jj]+(b-s[jj])[:,None]*slope
        e0=curve(a)-src0;eN=curve(b)-src1
        if curve.k==3:
            dc=curve.derivative()
            e1=e0+h[:,None]/3*(dc(a)-slope);e2=eN-h[:,None]/3*(dc(b)-slope)
            arr=np.concatenate((e0,e1,e2,eN))
        else:
            em=curve(mid)-(src0+src1)*.5
            e1=2*em-.5*(e0+eN)
            arr=np.concatenate((e0,e1,eN))
        return float(np.max(np.linalg.norm(arr,axis=1)))
    try:
        if len(s)<=512:
            sp=make_interp_spline(s,xy,k=3)
            err=proof(sp)
            if err<=eps:return sp,err
    except (ValueError,ArithmeticError):pass
    # Add only local extra knots at the measured chord corners, instead
    # of subdividing every long straight chord into thousands of spans.
    slopes=np.diff(xy,axis=0)/np.diff(s)[:,None]
    change=np.linalg.norm(np.diff(slopes,axis=0),axis=1)
    widths=np.minimum(np.minimum(np.diff(s)[:-1],np.diff(s)[1:])*.25,eps*.5/np.maximum(change,1e-12))
    for scale in (1.,.5,.25,.125):
        w=widths*scale
        k=np.unique(np.r_[s,s[1:-1]-w,s[1:-1]+w])
        if len(k)>2048 or np.any(np.diff(k)<1e-10):continue
        expanded=np.r_[k[0],k[0],k,k[-1],k[-1]]
        n=len(expanded)-3
        gr=(expanded[1:n+1]+expanded[2:n+2])*.5
        curve=BSpline(expanded,_profile_value(s,xy,gr),2)
        bound=proof(curve)
        if bound<=eps:return curve,bound
    return None


def measured_projected_extrusion_spec(vertices,triangles,tolerance_mm,*,axis_index=None,axis_vector=None,proof_records=None,allow_small_measured_strip=False):
    """Recovered open profile extruded along a measured Cartesian direction.

    A candidate may have varying axial end stations and real trim holes.
    It must retain original source topology, a bijective projected trim,
    and exact continuous chord and spline error bounds on every triangle.
    """
    from shapely.geometry import Polygon
    from .organic_surface import _trace_patch_boundary_loops
    from OCP.Geom import Geom_BSplineSurface
    from OCP.gp import gp_Pnt
    try:
        from OCP.TColgp import TColgp_Array2OfPnt as Array2
        from OCP.TColStd import TColStd_Array1OfReal as ArrR,TColStd_Array1OfInteger as ArrI
    except ImportError:
        from OCP.collections import Array2_gp_Pnt as Array2,Array1_double as ArrR,Array1_int as ArrI
    t=np.asarray(triangles,np.int64);verts=np.asarray(vertices,float)
    frame=None
    if axis_vector is not None:
        axis=np.asarray(axis_vector,float)
        if axis.shape!=(3,) or not np.all(np.isfinite(axis)) or np.linalg.norm(axis)<1e-12:return None
        axis=axis/np.linalg.norm(axis)
        ref=np.eye(3)[int(np.argmin(np.abs(axis)))]
        x=np.cross(ref,axis);x/=np.linalg.norm(x);y=np.cross(axis,x)
        frame=np.column_stack([x,y,axis]);verts=verts@frame
        axis_index=2
    if not (6 if allow_small_measured_strip else 8)<=len(t)<=5000 or tolerance_mm<=0:return None
    p=verts[t];cross=np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]);lens=np.linalg.norm(cross,axis=1)
    if np.any(lens<=1e-12):return None
    normals=cross/lens[:,None]
    ax=int(np.argmin(np.max(np.abs(normals),axis=0))) if axis_index is None else int(axis_index)
    if not 0<=ax<3 or np.max(np.abs(normals[:,ax]))>.05:return None
    dims=[i for i in range(3) if i!=ax];ids=np.unique(t);q=verts[ids];lo=float(q[:,ax].min());hi=float(q[:,ax].max())
    if hi-lo<10*tolerance_mm:return None
    loops=_trace_patch_boundary_loops(t)
    if not loops or len(loops)>32:return None
    if len(set(i for l in loops for i in l))!=sum(map(len,loops)):return None
    xy=q[:,dims];center=xy.mean(0);d=np.linalg.svd(xy-center,full_matrices=False)[2][0]
    iv=np.searchsorted(ids,t);axial=q[:,ax]-lo
    for direction in (d,-d):
        u=(xy-center)@direction
        uv=np.c_[u,axial];uvt=uv[iv]
        a,b=uvt[:,1]-uvt[:,0],uvt[:,2]-uvt[:,0]
        ar=.5*(a[:,0]*b[:,1]-a[:,1]*b[:,0])
        if np.any(ar<=1e-10):continue
        ul=[uv[np.searchsorted(ids,l)] for l in loops];signed=np.array([.5*np.sum(l[:,0]*np.roll(l[:,1],-1)-l[:,1]*np.roll(l[:,0],-1)) for l in ul])
        outer=np.flatnonzero(signed>1e-10)
        if len(outer)!=1 or np.any(np.abs(signed)<1e-10):continue
        order=[int(outer[0])]+[i for i in range(len(loops)) if i!=outer[0]]
        poly=Polygon(ul[order[0]],holes=[ul[i] for i in order[1:]])
        if not poly.is_valid or abs(poly.area-ar.sum())>max(1e-6,poly.area*1e-7):continue
        # Cluster only parameter stations within a strict observed
        # coordinate budget; use one actual source vertex per station.
        js=np.argsort(u,kind='stable');columns=[];start=0
        eps=min(.002,tolerance_mm*.04)
        for end in range(1,len(js)+1):
            if end==len(js) or u[js[end]]-u[js[start]]>eps:
                groups=js[start:end]
                if np.max(np.linalg.norm(xy[groups]-xy[groups[0]],axis=1))>tolerance_mm*.2:break
                choose=groups[0] if start==0 else (groups[-1] if end==len(js) else groups[len(groups)//2])
                columns.append(choose);start=end
        else:
            if not 4<=len(columns)<=1000:continue
            s=u[columns];ref=xy[columns]
            chord=_source_chord_error(s,ref,u[iv],xy[iv],limit=tolerance_mm*.35)
            if chord is None:continue
            budget=tolerance_mm*.8-chord
            fitted=_bounded_profile(s,ref,budget)
            if fitted is None:continue
            curve,err=fitted
            # Control hull in the measured profile directions prevents
            # an untrimmed excursion even between the source witnesses.
            if np.max(np.maximum(curve.c-ref.max(0),ref.min(0)-curve.c))>tolerance_mm*.8:continue
            uq,mu=np.unique(curve.t,return_counts=True);uk=ArrR(1,len(uq));um=ArrI(1,len(uq))
            for i,(x,k) in enumerate(zip(uq,mu),1):uk.SetValue(i,float(x));um.SetValue(i,int(k))
            vk=ArrR(1,2);vm=ArrI(1,2);vk.SetValue(1,0);vk.SetValue(2,hi-lo);vm.SetValue(1,2);vm.SetValue(2,2)
            poles=Array2(1,len(curve.c),1,2)
            for i,xy0 in enumerate(curve.c,1):
                xyz=np.zeros(3);xyz[dims]=xy0;xyz[ax]=lo
                poles.SetValue(i,1,gp_Pnt(*(frame@xyz if frame is not None else xyz)))
                xyz[ax]=hi;poles.SetValue(i,2,gp_Pnt(*(frame@xyz if frame is not None else xyz)))
            surf=Geom_BSplineSurface(poles,uk,vk,um,vm,curve.k,1,False,False)
            if proof_records is not None:
                proof={"source_triangles":len(t),"axis":ax,"profile_stations":len(s),"profile_poles":len(curve.c),"continuous_source_chord_error_mm":chord,"continuous_profile_error_mm":err,"continuous_source_bound_mm":chord+err}
                if frame is not None:proof["axis_direction_world"]=axis.tolist()
                proof_records.append(proof)
            return surf,[(np.asarray(loops[i]),ul[i]) for i in order]
    return None


def recover_projected_extrusion_charts(mesh,indices,tolerance_mm,*,max_attempts=240,debug=False,require_measured_curvature=False):
    """Open measured extrusion subsets within a larger connected source region.

    Axis/facing bins are merely a bounded search for candidates; their
    spatial and continuous source proof is always re-run on the full trim.
    No unclaimed source face is removed or promoted.
    """
    from .source_analytic_charts import _connected_indices
    ix=np.asarray(indices,np.int64);total=len(mesh.faces)
    if not 8<=len(ix)<=25000:return [],ix,[]
    available=np.zeros(total,bool);available[ix]=True
    normals=mesh.face_normals;areas=mesh.face_areas
    axes=sorted(range(3),key=lambda ax:-float(areas[ix[np.abs(normals[ix,ax])<.01]].sum()))
    found=[];proofs=[];attempts=0;seen=set()
    for eps in (.01,.001,.0001,.05):
        for axis in axes:
            a=ix[available[ix]&(np.abs(normals[ix,axis])<eps)]
            if len(a)<8:continue
            dims=[j for j in range(3) if j!=axis]
            n=normals[a][:,dims];k=np.argmax(np.abs(n),axis=1);lab=2*k+(n[np.arange(len(a)),k]>0)
            groups=_connected_indices(mesh,a)
            for b in np.unique(lab):groups+=_connected_indices(mesh,a[lab==b])
            groups=sorted(groups,key=lambda g:-float(areas[g].sum()))
            for g in groups:
                if attempts>=max_attempts or len(found)>=128:break
                g=g[available[g]]
                if not 8<=len(g)<=5000:continue
                # Earlier accepted groups may have split a candidate.
                for part in _connected_indices(mesh,g):
                    if not 8<=len(part)<=5000:continue
                    key=(axis,tuple(sorted(map(int,part))))
                    if key in seen:continue
                    seen.add(key);attempts+=1
                    if require_measured_curvature:
                        n=normals[part];mean=(n*areas[part,None]).sum(0)
                        length=np.linalg.norm(mean)
                        if length>1e-12 and np.min(n@(mean/length))>np.cos(np.deg2rad(.5)):continue
                    pp=[]
                    try:spec=measured_projected_extrusion_spec(mesh.vertices,mesh.faces[part],tolerance_mm,axis_index=axis,proof_records=pp)
                    except Exception:spec=None
                    if spec is None or not pp:continue
                    available[part]=False;found.append((part,spec));proofs.append(pp[0])
                    if attempts>=max_attempts:break
            if attempts>=max_attempts or len(found)>=128:break
        if attempts>=max_attempts or len(found)>=128:break
    if debug:print('PROJECTED_EXTRUSION_SUBSETS',len(ix),len(found),sum(len(g) for g,_ in found),attempts,flush=True)
    return found,ix[available[ix]],proofs


def recover_residual_measured_cylindrical_strips(mesh,residual,regions,fits,tol,debug=False,include_freeform=False):
    """Measure remaining source strips on verified fitted cylindrical axes.

    The fitted cylinder provides only a direction hypothesis. Coarse
    mesh chord deviation can prohibit an actual analytic cylinder. A
    continuously proven trimmed measured spline may represent the
    original source instead without inventing a nominal circular form.
    """
    from .source_analytic_charts import _connected_indices
    from ..core.types import PrimitiveType
    residual=np.asarray(residual,np.int64);n=len(mesh.faces)
    if not 6<=len(residual)<=2000:return [],residual,[]
    active=np.zeros(n,bool);active[residual]=True
    found=[];proofs=[];attempts=0
    for r in regions:
        fit=fits[r.region_id]
        if fit.ptype!=PrimitiveType.CYLINDER or fit.max_error>tol*.25:continue
        ix=r.face_indices[active[r.face_indices]]
        if len(ix)<6:continue
        axis=np.asarray(fit.params['axis'],float).copy();length=np.linalg.norm(axis)
        if length<1e-12 or not np.isfinite(length):continue
        axis/=length
        for g in _connected_indices(mesh,ix):
            if not 6<=len(g)<=500 or attempts>=80:continue
            attempts+=1
            nn=mesh.face_normals[g]
            if np.max(np.abs(nn@axis))>.025:continue
            # At least three distinct original angular stations, real
            # curvature rather than a plane split into small triangles.
            stations=[]
            for q in nn:
                if not any(float(q@p)>.99995 for p in stations):stations.append(q)
                if len(stations)>=3:break
            if len(stations)<3:continue
            pp=[]
            try:spec=measured_projected_extrusion_spec(mesh.vertices,mesh.faces[g],tol,axis_vector=axis,proof_records=pp,allow_small_measured_strip=True)
            except Exception:spec=None
            if spec is None or not pp:continue
            found.append((g,spec));active[g]=False;proofs.append({'kind':'measured_residual_cylindrical_strip','region_id':int(r.region_id),**pp[0]})
    if include_freeform:
        # A residual curved strip in a freeform region can still have a
        # measured extrusion direction from original facet normals. Require
        # at least three actual angular stations and a small third singular
        # value, then use exactly the same continuous source proof.
        for g in _connected_indices(mesh,residual[active[residual]]):
            if not 6<=len(g)<=500 or attempts>=100:continue
            attempts+=1
            nn=mesh.face_normals[g];stations=[]
            for q in nn:
                if not any(float(q@p)>.99995 for p in stations):stations.append(q)
                if len(stations)>=3:break
            if len(stations)<3:continue
            _,sv,V=np.linalg.svd(nn,full_matrices=False)
            if sv[1]<.02*sv[0] or sv[2]>.01*sv[0]:continue
            axis=V[-1]
            if np.max(np.abs(nn@axis))>.02:continue
            pp=[]
            try:spec=measured_projected_extrusion_spec(mesh.vertices,mesh.faces[g],tol,axis_vector=axis,proof_records=pp,allow_small_measured_strip=True)
            except Exception:spec=None
            if spec is None or not pp:continue
            found.append((g,spec));active[g]=False
            proofs.append({'kind':'measured_residual_freeform_extrusion','axis_singular_values':sv.tolist(),**pp[0]})
    if debug:print("SOURCE_RESIDUAL_MEASURED_STRIP",len(found),sum(len(g) for g,_ in found),flush=True)
    return found,residual[active[residual]],proofs
