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
    max_angle=float(np.max(np.ptp(triuv[:,:,0],axis=1)))
    if max_angle>np.pi/2:
        # The actual CAD-derived mesh can fan-triangulate precisely
        # measured small-radius fillets: some edges run across a quarter
        # circle even though many other observed angular stations exist.
        # This is not an accuracy relaxation: require independently dense
        # radial support and the identical continuous bound below.
        angular_stations=len(np.unique(np.round(theta/.02).astype(np.int64)))
        if radius>tol or max_angle>np.pi*.75 or angular_stations<12:return None
        if np.max(np.abs(np.linalg.norm(rad,axis=1)-radius))>min(tol*.1,radius*.05):return None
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

def _cone_source_bound(uv,xyz,origin,axis,u,v,r,alpha,limit,max_depth=15,max_triangles=300000,allow_apex=False):
    # S(theta,w)=origin+w*cos(a)*axis+(r+w*sin(a))*radial(theta).
    # Hessian bounds |S_uu|=radius, |S_uv|=|sin(a)|, S_vv=0.
    p=np.asarray(uv,float);q=np.asarray(xyz,float);checked=0;sa=np.sin(alpha);ca=np.cos(alpha)
    for depth in range(max_depth+1):
        checked+=len(p)
        if checked>max_triangles:return False
        rad=r+sa*p[:,:,1]
        if allow_apex:
            if np.any(rad<-1e-10):return False
            rad=np.maximum(rad,0.)
        elif np.any(rad<=1e-9):return False
        predicted=origin+ca*p[:,:,1,None]*axis+rad[:,:,None]*(np.cos(p[:,:,0,None])*u+np.sin(p[:,:,0,None])*v)
        err=np.linalg.norm(predicted-q,axis=2).max(1)
        if not np.isfinite(err).all() or np.any(err>limit):return False
        du=np.ptp(p[:,:,0],axis=1);dv=np.ptp(p[:,:,1],axis=1)
        bound=err+.5*(rad.max(1)*du**2+2*abs(sa)*du*dv)
        bad=bound>limit
        if not np.any(bad):return True
        p=p[bad];q=q[bad];rad=rad[bad]
        if depth==max_depth or checked+2*len(p)>max_triangles:return False
        delta=np.roll(p,-1,axis=1)-p
        score=rad.max(1)[:,None]*delta[:,:,0]**2+2*abs(sa)*np.abs(delta[:,:,0]*delta[:,:,1])
        edge=np.argmax(score,axis=1);i=np.arange(len(p))
        a,b,c=p[i,edge],p[i,(edge+1)%3],p[i,(edge+2)%3]
        x,y,z=q[i,edge],q[i,(edge+1)%3],q[i,(edge+2)%3]
        mid=(a+b)*.5;mid_xyz=(x+y)*.5
        p=np.concatenate((np.stack((a,mid,c),1),np.stack((mid,b,c),1)))
        q=np.concatenate((np.stack((x,mid_xyz,z),1),np.stack((mid_xyz,y,z),1)))
    return False


def _cone_support_bound(xyz,origin,axis,radius,alpha,limit,max_depth=14,max_triangles=300000,allow_apex=False):
    """Continuous normal-distance bound to a measured cone, not its trim.

    The signed residual cos(a)*(rho-r)-sin(a)*z is convex on source
    triangles. Its maximum occurs at a vertex; a supporting radial
    tangent plane bounds its minimum. Bisection tightens the lower bound.
    """
    p=np.asarray(xyz,float)-origin;checked=0;ca=np.cos(alpha);sa=np.sin(alpha)
    for depth in range(max_depth+1):
        checked+=len(p)
        if checked>max_triangles:return False
        z=p@axis;rad=p-z[:,:,None]*axis;rho=np.linalg.norm(rad,axis=2)
        signed=ca*(rho-radius)-sa*z
        if not np.isfinite(signed).all() or np.max(np.abs(signed))>limit:return False
        direction=rad.mean(axis=1);nn=np.linalg.norm(direction,axis=1)
        u=direction/np.maximum(nn,1e-30)[:,None]
        lower=ca*(np.einsum("ijk,ik->ij",rad,u)-radius)-sa*z
        # The closest projected generator must not reach the cone apex,
        # including the lower radial bound over each entire triangle.
        projected_radius_lower=radius+sa*ca*z+sa*sa*(np.einsum("ijk,ik->ij",rad,u)-radius)
        if allow_apex:
            if np.any(projected_radius_lower<-1e-8):return False
        elif np.any(projected_radius_lower<=1e-9):return False
        bound=np.maximum(signed.max(axis=1),-lower.min(axis=1))
        bad=bound>limit
        if not np.any(bad):return True
        p=p[bad];rad=rad[bad]
        if depth==max_depth or checked+2*len(p)>max_triangles:return False
        edge=np.argmax(np.linalg.norm(np.roll(rad,-1,axis=1)-rad,axis=2),axis=1)
        i=np.arange(len(p));a,b,c=p[i,edge],p[i,(edge+1)%3],p[i,(edge+2)%3]
        mid=(a+b)*.5
        p=np.concatenate((np.stack((a,mid,c),1),np.stack((mid,b,c),1)))
    return False


def _cone_projection_orientation(xyz,triuv,axis,u,v,alpha,sign):
    """Require the nonlinear closest-projection Jacobian's sign on every
    source triangle, not merely its three straight UV corner values."""
    n=np.cross(xyz[:,1]-xyz[:,0],xyz[:,2]-xyz[:,0]);nn=np.linalg.norm(n,axis=1)
    if np.any(nn<=1e-12):return False
    n=n/nn[:,None]*sign
    a=np.cos(alpha)*(n@u);b=np.cos(alpha)*(n@v);c=-np.sin(alpha)*(n@axis)
    lo=triuv[:,:,0].min(1);hi=triuv[:,:,0].max(1)
    f=lambda th:a*np.cos(th)+b*np.sin(th)+c
    minimum=np.minimum(f(lo),f(hi))
    stationary=np.arctan2(b,a)+np.pi
    stationary=stationary+2*np.pi*np.ceil((lo-stationary)/(2*np.pi))
    at=(stationary>=lo)&(stationary<=hi)
    minimum[at]=np.minimum(minimum[at],c[at]-np.hypot(a[at],b[at]))
    return bool(np.all(minimum>.15))


def _cone_spec(v,t,fit,tol):
    from OCP.Geom import Geom_ConicalSurface
    from OCP.gp import gp_Ax3,gp_Pnt,gp_Dir
    ids=np.unique(t);q=v[ids];data=v[t]
    axis=np.asarray(fit["axis"],float).copy();ln=float(np.linalg.norm(axis))
    if not np.isfinite(ln) or ln<=1e-12:return None
    axis/=ln;origin=np.asarray(fit["origin"],float);r=float(fit["ref_radius"]);alpha=float(fit["half_angle"])
    if not np.isfinite(r) or r<=0 or not np.isfinite(alpha) or not 0<abs(alpha)<np.pi*.49:return None
    d=q-origin;z=d@axis;rad=d-z[:,None]*axis
    if np.linalg.norm(rad,axis=1).min()<1e-8:return None
    # Select a seam strictly inside the largest unoccupied *observed*
    # angular gap. Area-centroid seams can cross a cone's actual trim,
    # especially when triangles near its apex have unbalanced areas.
    base=np.eye(3)[np.argmin(np.abs(axis))];base=np.cross(axis,base);base/=np.linalg.norm(base)
    second=np.cross(axis,base);angles=np.sort(np.arctan2(rad@second,rad@base))
    gaps=np.diff(np.r_[angles,angles[0]+2*np.pi]);j=int(np.argmax(gaps))
    seam=angles[j]+gaps[j]*.5
    u=np.cos(seam)*base+np.sin(seam)*second;vv=np.cross(axis,u)
    theta=np.mod(np.arctan2(rad@vv,rad@u),2*np.pi)
    if np.ptp(theta)>np.pi*1.35:return None
    uv=np.c_[theta,z/np.cos(alpha)];triuv=uv[np.searchsorted(ids,t)]
    if np.max(np.ptp(triuv[:,:,0],axis=1))>=np.pi:return None
    affine_proven=_cone_source_bound(triuv,data,origin,axis,u,vv,r,alpha,tol*.8)
    if not affine_proven:
        # A wide slanted source chord can be close to the actual cone
        # although its linear angular correspondence is not. Test a
        # separate normal-distance proof, with the true closest generator
        # projection, a nonfolding angular Jacobian and continuously
        # bounded source boundary correspondence before making a candidate.
        if not _cone_support_bound(data,origin,axis,r,alpha,tol*.8):return None
        uv[:,1]=z*np.cos(alpha)+(np.linalg.norm(rad,axis=1)-r)*np.sin(alpha)
        triuv=uv[np.searchsorted(ids,t)]
    a=triuv[:,1]-triuv[:,0];b=triuv[:,2]-triuv[:,0];sign=a[:,0]*b[:,1]-a[:,1]*b[:,0]
    if np.any(np.abs(sign)<1e-12):return None
    s=1 if sign.sum()>0 else -1
    loops=_loops_for_chart(v,t,uv,ids,s,tol)
    if loops is None:return None
    surface=Geom_ConicalSurface(gp_Ax3(gp_Pnt(*origin),gp_Dir(*axis),gp_Dir(*u)),alpha,r)
    if affine_proven:return surface,loops,s<0
    if not _cone_projection_orientation(data,triuv,axis,u,vv,alpha,s):return None
    # Use a piecewise-linear pcurve of the actual source line's closest
    # projection, with continuous chord verification for each interval.
    # This preserves the source 3-D edge and its original index exactly.
    cache={}
    def project_edge(a,b,uv0,uv1):
        key=tuple(np.r_[a,b,uv0,uv1])
        if key in cache:return cache[key]
        for intervals in (1,2,4,8,16,32,64):
            w=np.linspace(0.,1.,intervals+1);xyz=a[None,:]+w[:,None]*(b-a)
            rel=xyz-origin;axial=rel@axis;radial=rel-axial[:,None]*axis
            rho=np.linalg.norm(radial,axis=1)
            if np.any(rho<1e-9):return None
            theta=np.arctan2(radial@vv,radial@u)
            expected=uv0[0]+w*(uv1[0]-uv0[0])
            theta=theta+2*np.pi*np.round((expected-theta)/(2*np.pi))
            y=axial*np.cos(alpha)+(rho-r)*np.sin(alpha)
            params=np.c_[theta,y]
            if np.max(np.abs(params[[0,-1]]-np.stack((uv0,uv1))))>1e-7:return None
            params[0]=uv0;params[-1]=uv1
            edgeuv=np.stack((params[:-1],params[1:],params[:-1]),axis=1)
            edgexyz=np.stack((xyz[:-1],xyz[1:],xyz[:-1]),axis=1)
            if _cone_source_bound(edgeuv,edgexyz,origin,axis,u,vv,r,alpha,tol*.8):
                cache[key]=(w,params)
                return w,params
        return None
    from shapely.geometry import Polygon
    boundaries=[]
    for source_ids,params in loops:
        pieces=[]
        for i,(ia,ib) in enumerate(zip(source_ids,np.roll(source_ids,-1))):
            projected=project_edge(v[int(ia)],v[int(ib)],params[i],params[(i+1)%len(params)])
            if projected is None:return None
            pieces.append(projected[1][:-1])
        boundaries.append(np.vstack(pieces))
    poly=Polygon(boundaries[0],holes=boundaries[1:])
    if not poly.is_valid or poly.area<=1e-12:return None
    # All source parameter loop windings still agree with the original
    # oriented chart, including genuine holes.
    for j,xy in enumerate(boundaries):
        a=.5*np.sum(xy[:,0]*np.roll(xy[:,1],-1)-xy[:,1]*np.roll(xy[:,0],-1))
        if (j==0 and a<=0) or (j>0 and a>=0):return None
    return surface,loops,s<0,project_edge


def _connected_indices(mesh,ix):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    inv=np.full(len(mesh.faces),-1,np.int64);inv[ix]=np.arange(len(ix))
    a=inv[mesh.face_adjacency];a=a[(a>=0).all(1)]
    graph=coo_matrix((np.ones(len(a)),(a[:,0],a[:,1])),shape=(len(ix),len(ix)))
    n,l=connected_components(graph,directed=False)
    return [ix[l==i] for i in range(n)]

def _cylinder_partition(mesh,ix,fit,tol, spec=None):
    v=mesh.vertices;t=mesh.faces
    if spec is None:spec=_cylinder_spec
    a=spec(v,t[ix],fit,tol)
    if a is not None:return [(ix,a)]
    # Split only whole original triangles on actual source adjacency;
    # no fake cuts or invented seam geometry.
    axis=np.array(fit["axis"],float);axis/=np.linalg.norm(axis);origin=np.asarray(fit["origin"],float)
    radial=v[t[ix]].mean(1)-origin;radial-=np.outer(radial@axis,axis)
    base=np.eye(3)[np.argmin(np.abs(axis))];u=np.cross(axis,base);u/=np.linalg.norm(u);vv=np.cross(axis,u)
    theta=np.mod(np.arctan2(radial@vv,radial@u),2*np.pi)
    for n in ((2,4,8,16,32) if spec is _cone_spec else (2,4,8)):
        result=[]
        label=np.floor(theta*n/(2*np.pi)).astype(int)
        for i in range(n):
            part=ix[label==i]
            if not len(part):continue
            for sub in _connected_indices(mesh,part):
                a=spec(v,t[sub],fit,tol)
                if a is None:break
                result.append((sub,a))
            else:continue
            break
        else:
            if result and np.array_equal(np.sort(np.concatenate([x for x,_ in result])),np.sort(ix)):
                return result
    return None

def _cone_without_source_apex(mesh,ix,fit,tol):
    """Keep the actually observed cone-tip triangles as exact C residual.

    Angular parameterization is singular at a genuine apex. Do not
    collapse a source ring or invent a tip to close a native chart.
    Remove only triangles incident to the unique measured apex vertex
    from the native chart, and keep those same original triangles in the
    final reference. The annular remainder still needs native proof.
    """
    f=mesh.faces[ix];ids=np.unique(f);p=mesh.vertices[ids]
    axis=np.asarray(fit["axis"],float).copy();n=float(np.linalg.norm(axis))
    alpha=float(fit["half_angle"]);radius=float(fit["ref_radius"]);origin=np.asarray(fit["origin"],float)
    if not np.isfinite(n) or n<=1e-12 or not 0<abs(alpha)<np.pi*.49 or radius<=0:return None
    axis/=n;d=p-origin;z=d@axis;rho=np.linalg.norm(d-z[:,None]*axis,axis=1)
    apex=origin-radius/np.tan(alpha)*axis
    eps=min(tol*.05,.001)
    match=ids[(rho<=eps)&(np.linalg.norm(p-apex,axis=1)<=eps)]
    if len(match)!=1:return None
    tip=np.any(f==int(match[0]),axis=1)
    if not np.any(tip) or np.count_nonzero(~tip)<3:return None
    return ix[tip],_connected_indices(mesh,ix[~tip])


def _native_source_cone_tip(mesh,indices,fit,tol):
    """Native cone sectors at an actually observed source apex.

    The singular UV edge is degenerate, with one existing source vertex
    at both ends. Use a reference radius/plane translated from the measured
    tip along the measured axis; no synthetic tip point is introduced.
    """
    from OCP.Geom import Geom_ConicalSurface
    from OCP.gp import gp_Ax3,gp_Pnt,gp_Dir
    v=mesh.vertices;t=mesh.faces[indices];ids=np.unique(t)
    # We only receive the original tip fan: one unique vertex common to
    # every incident source triangle.
    common=set(map(int,t[0]))
    for tri in t[1:]:common.intersection_update(map(int,tri))
    if len(common)!=1:return None
    apex_id=next(iter(common));apex=v[apex_id]
    axis=np.asarray(fit["axis"],float).copy();axis/=np.linalg.norm(axis)
    alpha=float(fit["half_angle"]);old_radius=float(fit["ref_radius"])
    old_apex=np.asarray(fit["origin"],float)-old_radius/np.tan(alpha)*axis
    if np.linalg.norm(apex-old_apex)>min(tol*.05,.001):return None
    if alpha<0:axis=-axis;alpha=-alpha
    # Parametric reference shift leaves an exact measured apex, with the
    # actual original triangle fans rechecked on the resulting support.
    shift=max(.01,float(np.median((v[ids]-apex)@axis))*.5)
    origin=apex+shift*axis;radius=shift*np.tan(alpha);va=-radius/np.sin(alpha)
    if radius<=0 or not _cone_support_bound(v[t],origin,axis,radius,alpha,tol*.8,allow_apex=True):return None
    radial=v[t].mean(1)-apex;radial-=(radial@axis)[:,None]*axis
    base=np.eye(3)[np.argmin(np.abs(axis))];base=np.cross(axis,base);base/=np.linalg.norm(base);second=np.cross(axis,base)
    az=np.mod(np.arctan2(radial@second,radial@base),2*np.pi)
    for sectors in (4,8,16):
        result=[];labels=np.floor(az*sectors/(2*np.pi)).astype(int);failed=False
        for j in range(sectors):
            ix=indices[labels==j]
            if not len(ix):continue
            for sub in _connected_indices(mesh,ix):
                tri=mesh.faces[sub]
                from .organic_surface import _trace_patch_boundary_loops
                loops=_trace_patch_boundary_loops(tri)
                if loops is None or len(loops)!=1 or list(loops[0]).count(apex_id)!=1:
                    failed=True;break
                loop=np.asarray(loops[0],dtype=np.int64);k=int(np.flatnonzero(loop==apex_id)[0]);loop=np.roll(loop,-k)
                ring=loop[1:];q=v[ring]-origin;z=q@axis;rad=q-z[:,None]*axis
                angles=np.sort(np.arctan2(rad@second,rad@base));gaps=np.diff(np.r_[angles,angles[0]+2*np.pi]);k=int(np.argmax(gaps));seam=angles[k]+gaps[k]*.5
                u=np.cos(seam)*base+np.sin(seam)*second;vv=np.cross(axis,u)
                theta=np.mod(np.arctan2(rad@vv,rad@u),2*np.pi)
                if np.ptp(theta)>=np.pi or len(ring)<2:failed=True;break
                w=z*np.cos(alpha)+(np.linalg.norm(rad,axis=1)-radius)*np.sin(alpha)
                if np.any(w<=va+1e-9):failed=True;break
                # Same actual apex vertex appears twice only in UV:
                # the closing pcurve at constant apex V has zero 3-D length.
                uv=np.vstack(([theta[0],va],np.c_[theta,w],[theta[-1],va]))
                src=np.r_[loop,apex_id]
                area=.5*np.sum(uv[:,0]*np.roll(uv[:,1],-1)-uv[:,1]*np.roll(uv[:,0],-1))
                if abs(area)<1e-12:failed=True;break
                reverse=bool(area<0)
                if reverse:src=src[::-1];uv=uv[::-1]
                from shapely.geometry import Polygon
                if not Polygon(uv).is_valid:failed=True;break
                # The outer edge may have a large axial slope. Its
                # affine UV chord is not the actual projected boundary.
                # Reuse exact source-line parameters with a bounded
                # nonlinear projection. Only the observed singular apex
                # receives its duplicated angular endpoints.
                def make_projector(origin,u,vv,radius,va):
                    cache={}
                    def project(a,b,uv0,uv1):
                        key=tuple(np.r_[a,b,uv0,uv1])
                        if key in cache:return cache[key]
                        for intervals in (1,2,4,8,16,32,64):
                            w=np.linspace(0.,1.,intervals+1);xyz=a+w[:,None]*(b-a)
                            rel=xyz-origin;axial=rel@axis;radial=rel-axial[:,None]*axis
                            rho=np.linalg.norm(radial,axis=1)
                            expected=uv0[0]+w*(uv1[0]-uv0[0])
                            theta=np.arctan2(radial@vv,radial@u)
                            theta+=2*np.pi*np.round((expected-theta)/(2*np.pi))
                            near=rho<1e-8
                            if np.any(near & (np.linalg.norm(xyz-apex,axis=1)>1e-7)):return None
                            theta[near]=expected[near]
                            y=axial*np.cos(alpha)+(rho-radius)*np.sin(alpha)
                            params=np.c_[theta,y]
                            if np.max(np.abs(params[[0,-1]]-np.stack((uv0,uv1))))>1e-7:return None
                            params[0]=uv0;params[-1]=uv1
                            euv=np.stack((params[:-1],params[1:],params[:-1]),axis=1)
                            exyz=np.stack((xyz[:-1],xyz[1:],xyz[:-1]),axis=1)
                            if _cone_source_bound(euv,exyz,origin,axis,u,vv,radius,alpha,tol*.8,allow_apex=True):
                                cache[key]=(w,params);return w,params
                        return None
                    return project
                edge_projector=make_projector(origin,u,vv,radius,va)
                boundaries=[]
                for i in range(len(src)):
                    j=(i+1)%len(src)
                    e=edge_projector(v[src[i]],v[src[j]],uv[i],uv[j])
                    if e is None:failed=True;break
                    boundaries.append(e[1][:-1])
                if failed:break
                boundary=np.vstack(boundaries)
                if not Polygon(boundary).is_valid:failed=True;break
                # Every non-singular generator direction has the same
                # measured normal orientation throughout each fan triangle.
                pts=v[tri]-origin;z=pts@axis;rad=pts-z[:,:,None]*axis
                th=np.mod(np.arctan2(rad@vv,rad@u),2*np.pi)
                tips=tri==apex_id
                th[tips]=np.sum(np.where(tips,0.,th),axis=1)/2.
                triuv=np.stack((th,z),axis=2)
                if not _cone_projection_orientation(v[tri],triuv,axis,u,vv,alpha,-1 if reverse else 1):
                    failed=True;break
                surface=Geom_ConicalSurface(gp_Ax3(gp_Pnt(*origin),gp_Dir(*axis),gp_Dir(*u)),alpha,radius)
                result.append((sub,(surface,[(src,uv)],reverse,edge_projector,{apex_id})))
            if failed:break
        if not failed and result and np.array_equal(np.sort(np.concatenate([i for i,_ in result])),np.sort(indices)):
            return result
    return None


def _native_source_cone_tip_partial(mesh,indices,fit,tol):
    """Recover compatible source fan sectors, preserving folded slivers C.

    A few quantized source slivers can face the opposite direction. Do
    not silently reorient them or invent geometry. Retain those original
    triangles explicitly and verify every connected remaining fan using
    the same full native cone-tip proof.
    """
    triangles=mesh.faces[indices]
    common=set(map(int,triangles[0]))
    for tri in triangles[1:]:common.intersection_update(map(int,tri))
    if len(common)!=1:return None
    apex=mesh.vertices[next(iter(common))]
    axis=np.asarray(fit["axis"],float).copy();n=np.linalg.norm(axis)
    if n<=1.e-12:return None
    axis/=n;alpha=float(fit["half_angle"])
    if alpha<0:axis=-axis;alpha=-alpha
    radial=mesh.vertices[triangles].mean(1)-apex
    radial-= (radial@axis)[:,None]*axis
    length=np.linalg.norm(radial,axis=1)
    if np.any(length<=1.e-12):return None
    normals=np.cos(alpha)*radial/length[:,None]-np.sin(alpha)*axis
    orientation=np.einsum("ij,ij->i",mesh.face_normals[indices],normals)
    weights=mesh.face_areas[indices];sign=np.sign(orientation@weights)
    if sign==0:return None
    good=sign*orientation>.15
    if np.all(good) or not np.any(good) or weights[~good].sum()>.01*weights.sum():return None
    recovered=[]
    for part in _connected_indices(mesh,indices[good]):
        result=_native_source_cone_tip(mesh,part,fit,tol)
        if result is not None:recovered+=result
    return recovered or None


def _dominant_source_normal_parts(mesh, ix):
    """Connected charts on original triangles grouped by measured facing.

    A position median can split long, narrow paired facets into dozens
    of disconnected slivers. Dominant signed normal directions form
    height-projectable candidates without changing any source triangle.
    Each child remains connected on the real adjacency graph.
    """
    normals=mesh.face_normals[ix]
    axis=np.argmax(np.abs(normals),axis=1)
    labels=2*axis+(normals[np.arange(len(ix)),axis]>0)
    groups=[];directions=[]
    for lab in np.unique(labels):
        found=_connected_indices(mesh,ix[labels==lab])
        groups.extend(found)
        direction=np.eye(3)[int(lab)//2]*(1. if int(lab)%2 else -1.)
        directions.extend([direction]*len(found))
    if not 2<=len(groups)<=128 or max(map(len,groups))>=len(ix):return None
    if len(groups)>20:
        # Near a dominant-axis tie, a few skinny source triangles may
        # produce disconnected singleton bins. Attach only to an already
        # adjacent *compatible* height direction; this is a partition of
        # measured triangles, never a geometric bridge or a new vertex.
        owner=np.full(len(mesh.faces),-1,np.int64)
        for i,g in enumerate(groups):owner[g]=i
        adj=mesh.face_adjacency
        for i in sorted(range(len(groups)),key=lambda k:len(groups[k])):
            g=groups[i]
            if not 0<len(g)<12:continue
            pair=owner[adj];edges=pair[(pair[:,0]==i)^(pair[:,1]==i)]
            if not len(edges):continue
            nb=np.where(edges[:,0]==i,edges[:,1],edges[:,0])
            candidates=[]
            for j in np.unique(nb):
                if j<0 or len(groups[j])<12:continue
                dot=float(np.min(mesh.face_normals[g]@directions[j]))
                if dot>.15:candidates.append((int(np.count_nonzero(nb==j)),dot,len(groups[j]),int(j)))
            if not candidates:continue
            j=max(candidates)[-1]
            groups[j]=np.concatenate((groups[j],g));owner[g]=j
            groups[i]=np.empty(0,np.int64)
        groups=[g for g in groups if len(g)]
    if not 2<=len(groups)<=40 or max(map(len,groups))>=len(ix):return None
    # Refuse partitions dominated by tiny disconnected pieces. They are
    # unsuitable as smooth measured surfaces rather than source facets.
    if sum(len(g) for g in groups if len(g)<12)>.05*len(ix):return None
    return groups


def _local_measured_source_charts(mesh,indices,tol,budget):
    """Try native measured height charts on difficult small source regions.

    Recursion only partitions actual connected source triangles. Each
    accepted chart must carry the continuous source height proof; a
    merely good sampled fit is insufficient. Failed pieces stay exact C.
    """
    from .organic_surface import _fit_source_heightfield_patch
    from .dense_source_body import _split_normal_connected
    recovered=[];remaining=[];proofs=[]
    def visit(ix,depth):
        if len(ix)<12 or depth>6 or budget[0]<=0:
            remaining.extend(map(int,ix));return
        budget[0]-=1
        # Prefer a connected facing split for a whole large folded chart
        # whose average oriented normal cannot support a height function.
        if len(ix)>1500:
            parts=_dominant_source_normal_parts(mesh,ix)
            if parts is not None:
                for child in parts:visit(child,depth+1)
                return
            if len(ix)>4000:
                # Bounded large source patches are only admitted after a
                # real connected facing partition, not a giant extrapolation.
                remaining.extend(map(int,ix));return
        normals=mesh.face_normals[ix];weights=mesh.face_areas[ix]
        mean=(normals*weights[:,None]).sum(0)
        explicit=int(np.argmax(np.abs(normals.mean(0))))
        axes=(None,explicit)
        # A folded measured subset cannot be a single height chart in
        # the weighted or any coordinate frame. Split only connected
        # facing triangles before trying expensive impossible splines.
        if 48<=len(ix)<=1500 and np.linalg.norm(mean)>1.e-12:
            direction=mean/np.linalg.norm(mean)
            best_world=max(float(np.min(normals@q)) for q in np.vstack((np.eye(3),-np.eye(3))))
            if min(normals@direction)<=.15 and best_world<=.15:
                parts=_dominant_source_normal_parts(mesh,ix)
                if parts is not None:
                    for child in parts:visit(child,depth+1)
                    return
        if np.linalg.norm(mean)>1.e-12:
            mean/=np.linalg.norm(mean)
            default=int(np.argmax(np.abs(mean)))
            direction=np.eye(3)[default]*np.sign(mean[default])
            # The measured heightfield routine switches its default frame
            # to this same world direction in this case. Its explicit
            # retry is numerically the identical fit, including boundary
            # constraints. Skip only with safe margins from both branch
            # thresholds; other orientations retain the existing retry.
            if explicit==default and np.min(normals@mean)<.9499 and np.min(normals@direction)>.1501:
                axes=(None,)
            # When the default frame was snapped to a world direction,
            # the actual measured normal frame is a distinct source-
            # supported alternative. Try it only on bounded subcharts.
            if depth and len(ix)<=500 and np.min(normals@mean)>.1501 and np.min(normals@mean)<.9499 and np.min(normals@direction)>.1501 and float(mean@direction)<.9999:
                axes=axes+(-1,)
        for axis in axes:
            pp=[]
            result=_fit_source_heightfield_patch(mesh.faces[ix],mesh.vertices,tol,
                       grid_n=40,with_source_trim=True,multi_trim=True,dense=True,
                       axis_index=axis,proof_records=pp,force_measured_small=True,require_continuous_proof=True)
            if result is not None and result[1] is not None and pp:
                recovered.append((ix,result[1]));proofs.append(pp[0]);return
        if depth>=6 or len(ix)<24:
            remaining.extend(map(int,ix));return
        parts=_split_normal_connected(mesh,ix)
        if not 2<=len(parts)<=10:
            parts=_dominant_source_normal_parts(mesh,ix)
            if parts is None:
                remaining.extend(map(int,ix));return
        for child in parts:visit(child,depth+1)
    visit(indices,0)
    return recovered,remaining,proofs


def build_analytic_charts(mesh,regions,fits,tol=.025,debug=False,compact=False,return_evidence=False,allow_reference_residual=False,recover_residual=True,recover_heightfields=True,recover_projected=False,recover_measured_strips=False,recover_heightfield_groups=False,recover_terminal=False,recover_final_patches=False,recover_frontier=False,recover_shared_terminal_packets=False,recover_connected_terminal_packets=False,recover_torus=False,allow_large_measured=False,recover_dense_terminal_groups=False):
    # A residual reference must never be returned as an unlabelled native
    # analytic solid; the caller must retain explicit classification.
    if allow_reference_residual and not return_evidence:return None
    from ..core.types import PrimitiveType
    from ..export.step_audit import audit_shape,mesh_source_metrics
    from .organic_surface import _try_share_source_chart_edges
    from .feature_surfaces import _pack_connected_reference_patches
    from ..core.occ_compat import as_shell
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
    from OCP.BRepLib import BRepLib
    v=mesh.vertices;t=mesh.faces;specs=[];residual=[];height_proofs=[];ruled_proofs=[];height_charts={};projected_proofs=[]
    mega_source=recover_projected and 12000<=len(t)<=25000 and any(len(r.face_indices)>10000 for r in regions)
    # Complex source-conformed models may have many separate small
    # curved details. Budget per supported chart population rather than
    # aborting after the first 80 attempts, while retaining an upper
    # bound and the same geometry proof for every accepted chart.
    height_budget=[min(260,max(80,2*len(regions)+sum(len(r.face_indices)//400 for r in regions if fits[r.region_id].ptype==PrimitiveType.FREEFORM))) if len(t)>10000 or any(len(r.face_indices)>1500 and fits[r.region_id].ptype==PrimitiveType.FREEFORM for r in regions) else 80]
    if not getattr(mesh,"is_watertight",False) or (getattr(mesh,"preprocess_report",None) or {}).get("geometry_repair_applied"):
        return None
    max_triangles=(80000 if allow_large_measured else 50000) if allow_reference_residual else 25000
    max_regions=350 if allow_large_measured and allow_reference_residual else 200
    if not 500<=len(t)<=max_triangles or not 2<=len(regions)<=max_regions:return None
    source=mesh_source_metrics(v,t)
    if not source["is_volume"] or source["components"]!=1:return None
    torus_proofs=[]
    for r in regions:
        f=fits[r.region_id]
        for ix in _connected_indices(mesh,np.asarray(r.face_indices,dtype=int)):
            if f.ptype==PrimitiveType.PLANE:
                a=_plane_spec(v,t[ix],tol)
                ans=[(ix,a)] if a is not None else None
            elif f.ptype==PrimitiveType.CYLINDER:
                ans=_cylinder_partition(mesh,ix,f.params,tol)
            elif f.ptype==PrimitiveType.CONE:
                ans=_cylinder_partition(mesh,ix,f.params,tol,spec=_cone_spec)
                if ans is None and allow_reference_residual:
                    split=_cone_without_source_apex(mesh,ix,f.params,tol)
                    if split is not None:
                        tip,parts=split
                        partial=[];remaining=list(map(int,tip))
                        for sub in parts:
                            sr=_cylinder_partition(mesh,sub,f.params,tol,spec=_cone_spec)
                            if sr is None:remaining.extend(map(int,sub))
                            else:partial+=sr
                        if partial:
                            tip_native=_native_source_cone_tip(mesh,tip,f.params,tol)
                            if tip_native is None:tip_native=_native_source_cone_tip_partial(mesh,tip,f.params,tol)
                            if tip_native is not None:
                                partial+=tip_native
                                tipset={int(i) for subset,_ in tip_native for i in subset}
                                remaining=[x for x in remaining if x not in tipset]
                                if debug:print("NATIVE_MEASURED_CONE_APEX",r.region_id,len(tip),len(tip_native),flush=True)
                            residual.extend(remaining);ans=partial
                            if debug:print("CONE_APEX_REFERENCE",r.region_id,len(remaining),sum(len(j) for j,_ in partial),flush=True)
            elif f.ptype==PrimitiveType.TORUS and recover_torus:
                from .source_torus_chart import partition_torus_source
                tq=partition_torus_source(mesh,ix,f.params,tol)
                if tq is None:ans=None
                else:
                    ans,proofs=tq
                    torus_proofs.extend({"region_id":int(r.region_id),**pp} for pp in proofs)
                    if debug:print("MEASURED_TORUS_CHART",r.region_id,len(ix),len(ans),flush=True)
            else:ans=None
            if ans is None and allow_reference_residual and 8<=len(ix)<=5000:
                # Genuine two-station measured source extrusion; unlike a
                # generic inferred loft, every original facet is verified
                # against the original paired station graph.
                from .source_ruled_profile import measured_ruled_strip_spec
                try:ruled=measured_ruled_strip_spec(v,t[ix],tol)
                except Exception:ruled=None
                if ruled is not None:
                    ans=[(ix,ruled)]
                    ruled_proofs.append({"region_id":int(r.region_id),"source_triangles":len(ix),
                        "u_poles":int(ruled[0].NbUPoles()),"v_poles":int(ruled[0].NbVPoles())})
                    if debug:print("MEASURED_RULED_SOURCE",r.region_id,len(ix),flush=True)
            if ans is None and allow_reference_residual and mega_source and 8<=len(ix)<=5000:
                from .source_measured_extrusion import measured_projected_extrusion_spec
                pp=[]
                try:pr=measured_projected_extrusion_spec(v,t[ix],tol,proof_records=pp)
                except Exception:pr=None
                if pr is not None and pp:
                    ans=[(ix,pr)];projected_proofs.extend(pp)
            if ans is None and allow_reference_residual and mega_source and len(ix)>10000:
                from .source_measured_extrusion import recover_projected_extrusion_charts
                try:pr,left,pp=recover_projected_extrusion_charts(mesh,ix,tol,debug=debug)
                except Exception:pr=[]
                if pr:
                    ans=pr;residual.extend(left);projected_proofs.extend(pp)
            if ans is None and allow_reference_residual and 12<=len(ix)<=10000:
                native,left,proofs=_local_measured_source_charts(mesh,ix,tol,height_budget)
                if native:
                    ans=native;residual.extend(left)
                    for (_,measured_spec),p in zip(native,proofs):
                        proof={"region_id":int(r.region_id),**p}
                        height_proofs.append(proof)
                        height_charts[id(measured_spec[0])]=proof
                    if debug:print("LOCAL_NATIVE_NURBS",r.region_id,len(ix),len(left),len(native),flush=True)
            if ans is None:
                if debug:print("CHART_FAIL",r.region_id,f.ptype,len(ix),f.max_error,flush=True)
                if not allow_reference_residual:return None
                residual.extend(map(int,ix));continue
            specs+=ans
    if not specs:return None
    residual=np.asarray(residual,dtype=np.int64)
    baseline_specs=list(specs)
    baseline_residual=residual.copy()
    baseline_height=list(height_proofs)
    before_height=None
    residual_proofs=[]
    if allow_reference_residual and recover_residual and len(residual):
        from .source_residual_primitives import recover_residual_primitives,extend_source_charts,extend_measured_heightfields
        try:
            # Remove broad measured planar stations before re-evaluating
            # the neighboring cylindrical strips that they interrupted.
            # A bounded second pass cannot invent new source coverage.
            for _ in range(2):
                more,left,proof=recover_residual_primitives(mesh,residual,tol,debug)
                if not more:break
                specs+=more;residual=left;residual_proofs+=proof
                if not len(residual):break
            if len(residual):
                specs,residual,extension=extend_source_charts(mesh,specs,residual,tol,debug)
                residual_proofs+=extension
            if recover_heightfields and len(residual):
                before_height=(list(specs),residual.copy(),list(residual_proofs),list(height_proofs))
                try:
                    expanded,left,updates,extension=extend_measured_heightfields(mesh,specs,residual,tol,height_charts,debug)
                    if extension:
                        specs,residual=expanded,left
                        # Retain the identity of each measured chart after extension.
                        new_proofs=[updates.get(id(p),p) for p in height_proofs]
                        for (old_ix,old_spec),(new_ix,new_spec) in zip(before_height[0],expanded):
                            old=height_charts.get(id(old_spec[0]))
                            if old is not None:height_charts[id(new_spec[0])]=updates.get(id(old),old)
                        height_proofs=new_proofs
                        residual_proofs+=extension
                    else:before_height=None
                except Exception:
                    before_height=None
        except Exception:
            specs=baseline_specs;residual=baseline_residual;residual_proofs=[];height_proofs=baseline_height
    def finish(specs,residual,residual_proofs,height_proofs):
        if not np.array_equal(np.sort(np.concatenate([i for i,_ in specs]+[residual])),np.arange(len(t))):return None
        residual_area=float(mesh.face_areas[residual].sum()/mesh.face_areas.sum())
        # A highly tessellated small feature can contain many source triangles
        # while covering very little actual area. Permit a bounded larger C
        # residual only when at least 95% of physical area remains source-
        # verified native charts; never change the A/B gates.
        reference_limit=6500 if residual_area<=.05 else 3500
        if len(residual):
            # A large cast source can keep explicit facets as a compact
            # C reference, but only with substantial real native area
            # and source face reduction, never as a recovered B.
            if mega_source and projected_proofs:
                if residual_area>.65 or len(specs)+len(residual)>len(t)*.90:return None
            elif len(residual)>min(reference_limit,len(t)*.65) or residual_area>.45 or len(specs)+len(residual)>len(t)*.75:return None
        # Exact residual faces may themselves be coplanar triangulations.
        # Grouping these removes artificial diagonals without smoothing the
        # unsupported source curve or promoting the reference to A/B.
        residual_specs=[];exact_remaining=[]
        if len(residual):
            from scipy.sparse import coo_matrix
            from scipy.sparse.csgraph import connected_components
            inverse=np.full(len(t),-1,np.int64);inverse[residual]=np.arange(len(residual))
            a=inverse[mesh.face_adjacency];good=(a>=0).all(1)&(mesh.face_adjacency_angles<1e-5)
            e=a[good];g=coo_matrix((np.ones(len(e)),(e[:,0],e[:,1])),shape=(len(residual),len(residual)))
            n,l=connected_components(g,directed=False)
            for j in range(n):
                ix=residual[l==j]
                if len(ix)>1:
                    sq=_plane_spec(v,t[ix],1e-5)
                    if sq is not None:
                        residual_specs.append((ix,sq));continue
                exact_remaining.extend(map(int,ix))
            exact_remaining=np.asarray(exact_remaining,dtype=np.int64)
            if debug:print("EXACT_RESIDUAL_MERGE",len(residual),len(residual_specs),len(exact_remaining),flush=True)
        else:exact_remaining=residual
        all_specs=specs+residual_specs
        counters=None
        if compact and not len(residual) and all(len(spec)==3 for _,spec in all_specs):
            from .source_compact_edges import build_compact_analytic_shared_faces
            q=build_compact_analytic_shared_faces([s for _,s in specs],v,tol,debug)
            if q is None:return None
            faces,info,counters=q
        else:
            q=_try_share_source_chart_edges([s for _,s in all_specs],t[exact_remaining],v,tol)
            if q is None:return None
            faces,info=q
        if debug:print("SHARED",info,flush=True)
        if not info["brep_valid"] or info["free_edges"] or info["nonmanifold_edges"]:return None
        shells=_pack_connected_reference_patches(faces)
        if len(shells)!=1:return None
        solid=BRepBuilderAPI_MakeSolid(as_shell(shells[0])).Solid();BRepLib.OrientClosedSolid_s(solid)
        qa=audit_shape(solid)
        if debug:print("SOLID",qa,flush=True)
        if not qa["is_solid"] or qa["num_solids"]!=1 or qa["free_edges"] or qa["invalid_faces"] or qa["num_faces"]!=len(all_specs)+len(exact_remaining):return None
        if np.max(np.abs(np.asarray(qa["bbox_mm"])-np.r_[v.min(0),v.max(0)]))>tol:return None
        if abs(qa["volume_mm3"]-source["volume_mm3"])/source["volume_mm3"]>.01:return None
        evidence={"source_triangle_coverage":len(t),"native_faces":qa["num_faces"],"native_edges":qa["num_edges"],
                  "source_chart_count":len(specs),"measured_torus_proofs":torus_proofs,"source_analytic_only":not len(residual) and not height_proofs and not ruled_proofs and not projected_proofs,
                  "source_native_only":not len(residual),"measured_heightfield_proofs":height_proofs,"measured_ruled_proofs":ruled_proofs,"measured_projected_extrusion_proofs":projected_proofs,"large_projected_reference":bool(mega_source and projected_proofs and len(residual)),"residual_analytic_proofs":residual_proofs,
                  "edge_compaction":counters,"pre_export":qa,
                  "faceted_source_triangles":len(residual),"faceted_source_faces":len(residual_specs)+len(exact_remaining),"faceted_source_area_ratio":residual_area,
                  "reference_grade":"C" if len(residual) else None}
        return (solid,evidence) if return_evidence else solid

    def try_final_patches(specs,residual,prior,height):
        # Source isolation changes after strip and connected-chart recovery.
        # A second bounded attempt on the actual residual graph can reveal
        # supported cylinders or measured heightfields that were previously
        # mixed with unrelated source regions.
        if not recover_final_patches or not 20<=len(residual)<=300:return None
        from .source_residual_primitives import recover_residual_primitives
        try:
            more,left,extra=recover_residual_primitives(mesh,residual,tol,debug)
            proof=[{**p,"kind":"final_residual_"+p["kind"]} for p in extra]
            h=list(height);budget=[48];remain=[];measured=dict(height_charts)
            for group in sorted(_connected_indices(mesh,left),key=lambda ix:-float(mesh.face_areas[ix].sum())):
                if len(group)<12 or budget[0]<=0:
                    remain.extend(map(int,group));continue
                recovered,rest,pp=_local_measured_source_charts(mesh,group,tol,budget)
                more.extend(recovered);remain.extend(map(int,rest))
                for (_,spec),pr in zip(recovered,pp):
                    record={**pr,"source_stage":"final_residual"}
                    h.append(record);measured[id(spec[0])]=record
                    proof.append({"kind":"final_residual_measured_heightfield",**pr})
            remain=np.asarray(sorted(remain),np.int64)
            if len(residual)-len(remain)<6 or not more:return None
            if debug:print("FINAL_RESIDUAL_PATCHES",len(residual),len(remain),len(more),flush=True)
            if recover_frontier and 1<=len(remain)<=120:
                from .source_residual_primitives import recover_connected_residual_cylinders,extend_heightfield_frontier
                a,left2,p2=recover_residual_primitives(mesh,remain,tol,debug)
                b,left3,p3=recover_connected_residual_cylinders(mesh,left2,tol,debug)
                ext,final,updates,p4=extend_heightfield_frontier(mesh,specs+more+a+b,left3,tol,measured,debug)
                new_proof=[{**p,"kind":"frontier_residual_"+p["kind"]} for p in p2+p3+p4]
                if new_proof:
                    if recover_connected_terminal_packets and 0<len(final)<=32:
                        from .source_residual_primitives import extend_terminal_connected_packets
                        h1=[updates.get(id(p),p) for p in h]
                        m2={}
                        for (_,before),(_,after) in zip(specs+more+a+b,ext):
                            old=measured.get(id(before[0]))
                            if old is not None:m2[id(after[0])]=updates.get(id(old),old)
                        ex3,end3,up3,p6=extend_terminal_connected_packets(mesh,ext,final,tol,m2,debug)
                        if p6:
                            trial=finish(ex3,end3,prior+proof+new_proof+[{**p,"kind":"frontier_residual_"+p["kind"]} for p in p6],[up3.get(id(p),p) for p in h1])
                            if trial is not None:return trial
                    if recover_shared_terminal_packets and 2<=len(final)<=12:
                        from .source_residual_primitives import extend_shared_owner_terminal_packets
                        h1=[updates.get(id(p),p) for p in h]
                        m2={}
                        for (_,before),(_,after) in zip(specs+more+a+b,ext):
                            old=measured.get(id(before[0]))
                            if old is not None:m2[id(after[0])]=updates.get(id(old),old)
                        ext2,final2,up2,p5=extend_shared_owner_terminal_packets(mesh,ext,final,tol,m2,debug)
                        if p5:
                            trial=finish(ext2,final2,prior+proof+new_proof+[{**p,"kind":"frontier_residual_"+p["kind"]} for p in p5],[up2.get(id(p),p) for p in h1])
                            if trial is not None:return trial
                    trial=finish(ext,final,prior+proof+new_proof,[updates.get(id(p),p) for p in h])
                    if trial is not None:return trial
            return finish(specs+more,remain,prior+proof,h)
        except Exception as error:
            if debug:print("FINAL_RESIDUAL_PATCH_FAILED",error,flush=True)
            return None
    if allow_reference_residual and recover_residual and recover_measured_strips and len(residual)>=6:
        from .source_measured_extrusion import recover_residual_measured_cylindrical_strips
        old_projected=projected_proofs
        try:
            more,left,proof=recover_residual_measured_cylindrical_strips(mesh,residual,regions,fits,tol,debug,include_freeform=True)
            if more:
                projected_proofs=old_projected+proof
                if recover_heightfield_groups:
                    from .source_residual_primitives import extend_measured_heightfield_groups
                    expanded,remaining,updates,extra=extend_measured_heightfield_groups(mesh,specs+more,left,tol,height_charts,debug)
                    if extra:
                        updated_height=[updates.get(id(p),p) for p in height_proofs]
                        trial=try_final_patches(expanded,remaining,residual_proofs+proof+extra,updated_height)
                        if trial is not None:return trial
                        if recover_terminal:
                            from .source_residual_primitives import extend_terminal_source_charts
                            ex2,rem2,up2,new2,pr2=extend_terminal_source_charts(mesh,expanded,remaining,tol,dict(height_charts),debug)
                            if pr2:
                                trial=finish(ex2,rem2,residual_proofs+proof+extra+pr2,
                                     [up2.get(id(p),p) for p in updated_height+new2])
                                if trial is not None:return trial
                        # Complete source coverage and strict shared-edge validation
                        # must hold; otherwise preserve the prior measured strips.
                        trial=finish(expanded,remaining,residual_proofs+proof+extra,
                                     [updates.get(id(p),p) for p in height_proofs])
                        if trial is not None:return trial
                trial=try_final_patches(specs+more,left,residual_proofs+proof,height_proofs)
                if trial is not None:return trial
                trial=finish(specs+more,left,residual_proofs+proof,height_proofs)
                if trial is not None:return trial
        except Exception as error:
            if debug:print("SOURCE_RESIDUAL_MEASURED_STRIP_FAILED",error,flush=True)
        projected_proofs=old_projected
    result=try_final_patches(specs,residual,residual_proofs,height_proofs)
    if result is not None:return result
    if allow_large_measured and recover_dense_terminal_groups and 0<len(residual)<=32:
        from .source_residual_primitives import recover_dense_terminal_source_groups
        ex,left,updates,newh,proof=recover_dense_terminal_source_groups(mesh,specs,residual,tol,height_charts,debug)
        if proof:
            result=finish(ex,left,residual_proofs+proof,[updates.get(id(p),p) for p in height_proofs]+newh)
            if result is not None:return result
    result=finish(specs,residual,residual_proofs,height_proofs)
    if result is None and before_height is not None:
        result=finish(*before_height)
    if result is None and residual_proofs:
        return finish(baseline_specs,baseline_residual,[],baseline_height)
    return result
