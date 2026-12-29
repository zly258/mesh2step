"""Feature-preserving bilateral mesh denoising and hole filling for noisy 3D scans."""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import trimesh


def _triangulate_simple_loop(points):
    """Deterministic ear clipping of a verified planar simple polygon."""
    pts = np.asarray(points,dtype=float)
    center = pts.mean(axis=0)
    _,_,vt = np.linalg.svd(pts-center,full_matrices=False)
    if np.max(np.abs((pts-center)@vt[2])) > 0.05:
        return None
    uv = (pts-center)@vt[:2].T
    nxt = np.roll(uv,-1,axis=0)
    signed = float(np.sum(uv[:,0]*nxt[:,1]-uv[:,1]*nxt[:,0]))
    if abs(signed)<1e-10:
        return None
    sign = 1 if signed>0 else -1
    def cross(a,b,c):
        d=b-a; e=c-a
        return float(d[0]*e[1]-d[1]*e[0])
    # A proper crossing in a non-adjacent edge pair is not a simple loop.
    n=len(uv)
    for i in range(n):
        for j in range(i+2,n):
            if i==0 and j==n-1:
                continue
            a,b,c,d=uv[i],uv[(i+1)%n],uv[j],uv[(j+1)%n]
            if cross(a,b,c)*cross(a,b,d)<-1e-12 and cross(c,d,a)*cross(c,d,b)<-1e-12:
                return None
    work=list(range(n)); result=[]
    while len(work)>3:
        found=False
        for k,b in enumerate(work):
            a=work[k-1]; c=work[(k+1)%len(work)]
            if sign*cross(uv[a],uv[b],uv[c])<=1e-9:
                continue
            others=[i for i in work if i not in (a,b,c)]
            if any(min(sign*cross(uv[a],uv[b],uv[i]),sign*cross(uv[b],uv[c],uv[i]),sign*cross(uv[c],uv[a],uv[i]))>=-1e-9 for i in others):
                continue
            result.append((a,b,c));work.pop(k);found=True;break
        if not found:
            return None
    if sign*cross(*uv[work])<=1e-9:
        return None
    result.append(tuple(work))
    return result


def fill_mesh_holes(mesh: trimesh.Trimesh, max_loop_len: int = 64, max_diameter_mm: float = 50.0) -> int:
    """Explicit scan repair for bounded, simple, nearly planar open loops.

    Do not fan-cap nonplanar/branched/oversize boundaries; a legitimate
    opening cannot be distinguished from missing scan data automatically.
    The caller records the modification and keeps repaired data reference-only.
    """
    if mesh.is_watertight:
        return 0
    faces = np.asarray(mesh.faces,dtype=np.int64)
    verts = np.asarray(mesh.vertices,dtype=float)
    edge_counts = defaultdict(int)
    directed = []
    for face in faces:
        for u,v in zip(face,np.roll(face,-1)):
            a,b=int(u),int(v)
            edge_counts[tuple(sorted((a,b)))] += 1
            directed.append((a,b))
    if any(n>2 for n in edge_counts.values()):
        return 0
    outgoing=defaultdict(list);incoming=defaultdict(list)
    for a,b in directed:
        if edge_counts[tuple(sorted((a,b)))]==1:
            outgoing[b].append(a);incoming[a].append(b)
    visited=set();new_faces=[]
    for start in sorted(outgoing):
        if start in visited:
            continue
        loop=[]; cur=start
        while cur not in visited and len(loop)<=max_loop_len:
            if len(outgoing[cur])!=1 or len(incoming[cur])!=1:
                break
            visited.add(cur);loop.append(cur);cur=outgoing[cur][0]
        if cur!=start or not 3<=len(loop)<=max_loop_len:
            continue
        xyz=verts[loop]
        if np.max(np.linalg.norm(xyz[:,None]-xyz[None,:],axis=2))>max_diameter_mm:
            continue
        triangles=_triangulate_simple_loop(xyz)
        if triangles is None:
            continue
        new_faces.extend([[loop[i] for i in tri] for tri in triangles])
    if new_faces:
        mesh.faces=np.vstack([faces,np.asarray(new_faces,dtype=np.int64)])
        try:
            trimesh.repair.fix_winding(mesh)
            trimesh.repair.fix_normals(mesh)
        except Exception:
            pass
    return len(new_faces)


def _fixed_feature_vertices(mesh, angle_deg):
    fixed = np.zeros(len(mesh.vertices), dtype=bool)
    sharp = np.asarray(mesh.face_adjacency_edges)[np.asarray(mesh.face_adjacency_angles) >= np.deg2rad(angle_deg)]
    fixed[sharp.ravel()] = True
    counts = np.bincount(np.asarray(mesh.edges_unique_inverse), minlength=len(mesh.edges_unique))
    fixed[np.asarray(mesh.edges_unique)[counts == 1].ravel()] = True
    return fixed


def _coarse_planar_denoise(mesh, cap, fixed):
    """For coarse CAD/scan meshes, only project well-supported planar neighborhoods.

    Bilateral normal smoothing of sparse curved facets can move them much
    farther than the actual scan noise. A local plane is accepted only where
    its residual is below the displacement budget; elsewhere do nothing.
    """
    vertices = np.asarray(mesh.vertices, dtype=float)
    out = vertices.copy()
    neighbors = mesh.vertex_neighbors
    for i, ns in enumerate(neighbors):
        if fixed[i] or len(ns) < 3:
            continue
        ids = sorted((set(ns) | {j for n in ns for j in neighbors[n]}) - {i})
        ids = [j for j in ids if not fixed[j] or j in ns]
        if len(ids) < 5:
            continue
        q = vertices[ids]
        c = q.mean(axis=0)
        _, sigma, vt = np.linalg.svd(q-c, full_matrices=False)
        if sigma[1] < cap*0.6 or sigma[2]/np.sqrt(len(q)) > cap*0.45:
            continue
        normal = vt[2]
        d = float(np.dot(vertices[i]-c,normal))
        if abs(d) <= cap:
            out[i] = vertices[i] - 0.7*d*normal
    return trimesh.Trimesh(vertices=out,faces=np.asarray(mesh.faces),process=False)


def bilateral_denoise_mesh(
    mesh: trimesh.Trimesh,
    iterations: int = 4,
    sigma_s_factor: float = 1.5,
    sigma_r_deg: float = 20.0,
    vertex_iterations: int = 3,
    max_displacement_mm: float = 0.05,
    preserve_feature_angle_deg: float = 45.0,
) -> trimesh.Trimesh:
    """Feature-preserving bilateral normal filtering + least-squares vertex update.

    Smooths Gaussian scan noise on planar and curved surfaces while preserving
    sharp edges and creases (Zheng et al. / Sun et al. formulation).
    """
    if iterations <= 0 or len(mesh.faces) == 0:
        return mesh

    vertices = np.asarray(mesh.vertices, dtype=np.float64).copy()
    original_vertices = vertices.copy()
    faces = np.asarray(mesh.faces, dtype=np.int64)
    adj = np.asarray(mesh.face_adjacency, dtype=np.int64)
    if len(adj) == 0:
        return mesh

    # Build symmetric adjacency arrays for vectorized bilateral weighting
    src = np.concatenate([adj[:, 0], adj[:, 1]])
    dst = np.concatenate([adj[:, 1], adj[:, 0]])

    # Compute mean edge length to scale spatial sigma_s automatically
    edges_unique = mesh.edges_unique
    mean_edge = float(
        np.mean(np.linalg.norm(vertices[edges_unique[:, 1]] - vertices[edges_unique[:, 0]], axis=1))
    )
    fixed = _fixed_feature_vertices(mesh, preserve_feature_angle_deg)
    if max_displacement_mm <= 0:
        return mesh.copy()
    if mean_edge > 8*max_displacement_mm:
        return _coarse_planar_denoise(mesh, max_displacement_mm, fixed)
    sigma_s = max(1e-6, mean_edge * sigma_s_factor)
    sigma_r = float(np.sin(np.deg2rad(sigma_r_deg)))

    # Initial face normals & centroids
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    normals = cross / (2.0 * areas[:, None] + 1e-12)
    centroids = (v0 + v1 + v2) / 3.0

    # Step 1: Iterative bilateral face normal filtering
    filtered_n = normals.copy()
    for _ in range(iterations):
        dc = centroids[src] - centroids[dst]
        dist_sq = np.einsum("ij,ij->i", dc, dc)
        dn = filtered_n[src] - filtered_n[dst]
        norm_sq = np.einsum("ij,ij->i", dn, dn)

        w_s = np.exp(-0.5 * dist_sq / (sigma_s * sigma_s))
        w_r = np.exp(-0.5 * norm_sq / (sigma_r * sigma_r + 1e-12))
        w = areas[dst] * w_s * w_r

        # Accumulate weighted normals per face (including self weight)
        new_n = filtered_n * areas[:, None]
        np.add.at(new_n, src, filtered_n[dst] * w[:, None])
        lens = np.linalg.norm(new_n, axis=1, keepdims=True)
        filtered_n = new_n / np.where(lens < 1e-12, 1.0, lens)

    # Step 2: Update vertices to align triangles with filtered normals
    num_verts = len(vertices)
    # Precompute vertex-to-face incidence counts
    v_counts = np.zeros(num_verts, dtype=np.float64)
    np.add.at(v_counts, faces[:, 0], 1.0)
    np.add.at(v_counts, faces[:, 1], 1.0)
    np.add.at(v_counts, faces[:, 2], 1.0)
    v_counts = np.maximum(v_counts, 1.0)

    for _ in range(vertex_iterations):
        centroids = (vertices[faces[:, 0]] + vertices[faces[:, 1]] + vertices[faces[:, 2]]) / 3.0
        delta = np.zeros_like(vertices)
        for corner in range(3):
            vi = faces[:, corner]
            diff = centroids - vertices[vi]
            proj = np.einsum("ij,ij->i", diff, filtered_n)[:, None] * filtered_n
            np.add.at(delta, vi, proj)
        vertices = vertices + 0.5 * (delta / v_counts[:, None])
        displacement = vertices-original_vertices
        norm = np.linalg.norm(displacement,axis=1)
        factor = np.minimum(1., max(0.,max_displacement_mm)/np.maximum(norm,1e-12))
        vertices = original_vertices + displacement*factor[:,None]
        vertices[fixed] = original_vertices[fixed]

    cleaned = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    return cleaned


# ---------------------------------------------------------------------------
# Outlier spike removal (moved from qa_report into io.denoising)
# ---------------------------------------------------------------------------

def _build_mesh_topology(
    num_verts: int, faces: np.ndarray
) -> tuple[list[list[int]], list[list[int]], dict[tuple[int, int], list[int]]]:
    """Build 1-ring vertex neighbors, vertex->faces, and undirected edge->faces maps."""
    v_neighbors_sets: list[set[int]] = [set() for _ in range(num_verts)]
    v_faces: list[list[int]] = [[] for _ in range(num_verts)]
    edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)

    for fi, (a, b, c) in enumerate(faces):
        ia, ib, ic = int(a), int(b), int(c)
        v_neighbors_sets[ia].update((ib, ic))
        v_neighbors_sets[ib].update((ia, ic))
        v_neighbors_sets[ic].update((ia, ib))
        v_faces[ia].append(fi)
        v_faces[ib].append(fi)
        v_faces[ic].append(fi)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            key = (u, v) if u < v else (v, u)
            edge_faces[key].append(fi)

    v_neighbors = [sorted(s) for s in v_neighbors_sets]
    return v_neighbors, v_faces, edge_faces


def _compute_face_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Compute unit face normals for all triangles."""
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(cross, axis=1, keepdims=True)
    return cross / np.where(norms < 1e-12, 1.0, norms)


def remove_outlier_spikes(
    mesh: trimesh.Trimesh,
    mad_thresh: float = 4.5,
    iterations: int = 2,
) -> tuple[trimesh.Trimesh, int]:
    """Detect and repair isolated 3D scan outlier spikes while protecting sharp CAD edges/corners.

    For each vertex i, computes distance d_i to its 1-ring neighbor centroid and global MAD.
    Vertices exceeding ``median + mad_thresh * MAD`` that are local peaks among spike
    candidates (1-ring NMS) and exhibit isolated normal discontinuity across their 1-ring
    perimeter (distinguishing scan spikes from true sharp edges/corners where incident faces
    remain coplanar with exterior neighbors and exterior rings span multiple planes) are
    projected back onto their 1-ring local plane.

    Returns:
        (repaired_mesh, num_repaired_vertices)
    """
    vertices = np.asarray(mesh.vertices, dtype=np.float64).copy()
    faces = np.asarray(mesh.faces, dtype=np.int64).copy()
    num_verts = len(vertices)
    if num_verts < 4 or len(faces) == 0 or iterations <= 0:
        return trimesh.Trimesh(vertices=vertices, faces=faces, process=False), 0

    bbox_diag = float(np.linalg.norm(vertices.max(axis=0) - vertices.min(axis=0)))
    if bbox_diag < 1e-12:
        return trimesh.Trimesh(vertices=vertices, faces=faces, process=False), 0

    v_neighbors, v_faces, edge_faces = _build_mesh_topology(num_verts, faces)
    repaired_set: set[int] = set()

    for _ in range(iterations):
        face_normals = _compute_face_normals(vertices, faces)

        # 1. Compute 1-ring centroid and distance d_i for every vertex
        centroids = np.copy(vertices)
        d_vals = np.zeros(num_verts, dtype=np.float64)
        valid_mask = np.zeros(num_verts, dtype=bool)

        for i in range(num_verts):
            nbrs = v_neighbors[i]
            if len(nbrs) < 3:
                continue
            c = vertices[nbrs].mean(axis=0)
            centroids[i] = c
            d_vals[i] = float(np.linalg.norm(vertices[i] - c))
            valid_mask[i] = True

        valid_d = d_vals[valid_mask]
        if len(valid_d) < 4:
            break

        med = float(np.median(valid_d))
        mad = float(np.median(np.abs(valid_d - med)))
        # Guard against zero MAD on perfectly regular planar grids
        effective_mad = max(mad, 1e-4 * bbox_diag)
        dist_cutoff = med + mad_thresh * effective_mad

        cand_mask = valid_mask & (d_vals > dist_cutoff)
        # On anisotropic meshes (e.g. long cylinder strips + fine caps), raw 1-ring
        # centroid distance has a huge MAD that masks isolated normal-direction spikes.
        # Supplement with an orthogonal displacement check against the 1-ring vertex-normal.
        if mad > 0.25 * max(med, 1e-12):
            h_vals = np.zeros(num_verts, dtype=np.float64)
            for i in range(num_verts):
                if not valid_mask[i]:
                    continue
                inc_f = v_faces[i]
                if len(inc_f) < 3:
                    continue
                vn = face_normals[inc_f].mean(axis=0)
                vnn = float(np.linalg.norm(vn))
                if vnn > 1e-9:
                    h_vals[i] = abs(float(np.dot(vertices[i] - centroids[i], vn / vnn)))
            valid_h = h_vals[valid_mask]
            if len(valid_h) >= 4:
                h_med = float(np.median(valid_h))
                h_mad = float(np.median(np.abs(valid_h - h_med)))
                h_eff_mad = max(h_mad, 1e-4 * bbox_diag)
                h_cutoff = h_med + mad_thresh * h_eff_mad
                cand_mask = cand_mask | (valid_mask & (h_vals > h_cutoff))

        candidates = np.where(cand_mask)[0]
        if len(candidates) == 0:
            break

        # 2. First filter candidates by 1-ring perimeter normal discontinuity & exterior coherence
        spike_candidates: dict[int, np.ndarray] = {}

        for vi in candidates:
            i = int(vi)
            inc_faces = v_faces[i]
            if len(inc_faces) < 3:
                continue

            perim_angles_deg: list[float] = []
            ext_normals: list[np.ndarray] = []

            for fi in inc_faces:
                tri = faces[fi]
                opp = [int(v) for v in tri if int(v) != i]
                if len(opp) != 2:
                    continue
                key = (opp[0], opp[1]) if opp[0] < opp[1] else (opp[1], opp[0])
                adj_fs = edge_faces.get(key, [])
                for fj in adj_fs:
                    if fj != fi:
                        dot = float(np.clip(np.dot(face_normals[fi], face_normals[fj]), -1.0, 1.0))
                        perim_angles_deg.append(float(np.rad2deg(np.arccos(dot))))
                        ext_normals.append(face_normals[fj])

            if len(perim_angles_deg) < 2:
                continue

            ang_arr = np.asarray(perim_angles_deg, dtype=np.float64)
            med_perim_ang = float(np.median(ang_arr))
            frac_tilted = float(np.mean(ang_arr > 4.0))

            # Protect sharp edges/corners and non-spike 1-ring neighbors of a spike
            if med_perim_ang < 8.0 or frac_tilted < 0.65:
                continue

            # Exterior ring normal coherence: smooth/planar surrounds have coherence > 0.80,
            # while 90-deg sharp edges (~0.707) and 90-deg corners (~0.577) are protected.
            ext_arr = np.asarray(ext_normals, dtype=np.float64)
            ext_coherence = float(np.linalg.norm(ext_arr.mean(axis=0)))
            if ext_coherence < 0.80:
                continue

            # 3. Compute 1-ring local plane via PCA (with exterior-normal fallback if degenerate)
            nbrs = v_neighbors[i]
            nbr_pts = vertices[nbrs]
            c = centroids[i]
            rel_nbrs = nbr_pts - c
            _, _s_vals, vt = np.linalg.svd(rel_nbrs, full_matrices=False)
            plane_n = vt[-1]
            n_norm = float(np.linalg.norm(plane_n))
            if n_norm < 1e-12:
                plane_n = ext_arr.mean(axis=0)
                plane_n /= float(np.linalg.norm(plane_n)) + 1e-12
            else:
                plane_n = plane_n / n_norm

            # Verify the vertex actually juts out of the 1-ring local plane
            diff = vertices[i] - c
            signed_h = float(np.dot(diff, plane_n))
            if abs(signed_h) < 1e-4 * bbox_diag:
                continue

            # Project vertex orthogonally onto the 1-ring local plane
            proj = vertices[i] - signed_h * plane_n

            # If the projected point drifted far outside the 1-ring radius (oblique spike), pull to centroid
            nbr_radii = np.linalg.norm(rel_nbrs, axis=1)
            max_nbr_r = float(np.max(nbr_radii)) if len(nbr_radii) > 0 else 0.0
            if max_nbr_r > 1e-12 and float(np.linalg.norm(proj - c)) > 1.5 * max_nbr_r:
                proj = c

            spike_candidates[i] = proj

        if not spike_candidates:
            break

        # 4. 1-ring Non-Maximum Suppression among spike candidates:
        # prevents flat vertices sitting between two spikes from being pulled off-plane
        # before the actual spike peaks are flattened (any true adjacent spike is caught next iter).
        updates: dict[int, np.ndarray] = {}
        for i, proj in spike_candidates.items():
            if any((j in spike_candidates) and (d_vals[j] > d_vals[i]) for j in v_neighbors[i]):
                continue
            updates[i] = proj

        if not updates:
            break

        for idx, new_pos in updates.items():
            vertices[idx] = new_pos
            repaired_set.add(idx)

    cleaned = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    try:
        trimesh.repair.fix_normals(cleaned)
    except Exception:
        pass
    return cleaned, len(repaired_set)


def recover_isolated_cylinder_rim_spikes(mesh: trimesh.Trimesh, *, noise_mm: float=.08):
    """Repair rare rim spikes on a strongly supported capped-cylinder scan.

    Local planar spike filtering correctly protects design edges but cannot
    fix a spike displaced along the intersection of a cylinder and its cap.
    This optional secondary repair requires independently inferred geometry,
    >=98% source point support, both measured caps and side normals, and
    only small isolated connected outlier clusters. It never replaces the
    entire mesh with a cylinder; unchanged vertices and triangles stay intact.
    """
    from scipy.optimize import least_squares
    from ..geometry.fitting import _orthonormal_basis

    vertices=np.asarray(mesh.vertices,dtype=float)
    faces=np.asarray(mesh.faces,dtype=np.int64)
    if not 80<=len(vertices)<=10000 or not mesh.is_watertight:
        return mesh,0
    mean=vertices.mean(axis=0)
    diag=float(np.linalg.norm(np.ptp(vertices,axis=0)))
    if diag<1e-6:
        return mesh,0
    # Absolute source tolerance remains millimetres. Never scale with the
    # size of the model to erase a larger real flange or protrusion.
    noise=max(.005,min(.15,float(noise_mm)))
    support_tol=min(.25,noise*2.5)
    spike_min=max(.25,noise*6.)
    _,axes=np.linalg.eigh(np.cov((vertices-mean).T))
    best=None
    for axis0 in axes.T:
        u,v=_orthonormal_basis(axis0)
        def unpack(x):
            axis=axis0+x[0]*u+x[1]*v
            axis/=max(np.linalg.norm(axis),1e-12)
            return axis,mean+x[2:5],float(x[5]),float(x[6])
        def residual(x):
            axis,c,R,H=unpack(x)
            dv=vertices-c;h=dv@axis
            rho=np.linalg.norm(dv-h[:,None]*axis,axis=1)
            dd=np.column_stack((rho-R,np.abs(h)-H))
            return np.minimum(dd.max(axis=1),0.)+np.linalg.norm(np.maximum(dd,0.),axis=1)
        d=vertices-mean;h=d@axis0;rho=np.linalg.norm(d-h[:,None]*axis0,axis=1)
        x0=np.r_[0.,0.,np.zeros(3),max(.001,np.quantile(rho,.8)),max(.001,np.quantile(abs(h),.8))]
        try:
            opt=least_squares(residual,x0,bounds=([-1,-1,*([-diag]*3),.0005,.0005],[1,1,*([diag]*3),diag,diag]),
                              loss="soft_l1",f_scale=noise,max_nfev=60)
        except (ValueError,np.linalg.LinAlgError):
            continue
        error=np.abs(residual(opt.x))
        support=float(np.mean(error<=support_tol))
        if support<.98:
            continue
        score=(support,-float(np.mean(error[error<=support_tol])))
        if best is None or score>best[0]:
            best=(score,unpack(opt.x),error)
    if best is None:
        return mesh,0
    _,(axis,center,R,H),error=best
    high=error>spike_min
    count=int(high.sum())
    if count==0 or count>max(3,int(.01*len(vertices))):
        return mesh,0

    # Genuine cylinders have both end caps and a lateral band on the
    # measured source; a nearly cylindrical open ring is not sufficient.
    ct=np.asarray(mesh.triangles_center)-center;h=ct@axis
    radial=ct-h[:,None]*axis;rho=np.linalg.norm(radial,axis=1)
    n=np.asarray(mesh.face_normals);area=np.asarray(mesh.area_faces)
    local=~high[faces].any(axis=1)
    nz=n@axis
    nr=np.einsum("ij,ij->i",n,radial/np.maximum(rho[:,None],1e-12))
    cap_top=local&(abs(h-H)<support_tol)&(nz>.85)
    cap_bottom=local&(abs(h+H)<support_tol)&(nz<-.85)
    side=local&(abs(rho-R)<support_tol)&(nr>.85)
    full_area=float(area.sum())
    if min(area[cap_top].sum(),area[cap_bottom].sum(),area[side].sum())<.04*full_area:
        return mesh,0
    if area[cap_top|cap_bottom|side].sum()<.85*full_area:
        return mesh,0
    # Exclude small spikes attached to larger unresolved features, and
    # don't move an entire shaft, rib or a contiguous group of details.
    pending=set(np.flatnonzero(high).tolist())
    repair=[]
    while pending:
        k=pending.pop();cluster={k};todo=[k]
        while todo:
            i=todo.pop()
            for j in mesh.vertex_neighbors[i]:
                if j in pending:
                    pending.remove(j);cluster.add(j);todo.append(j)
        if len(cluster)>3:
            continue
        exterior={int(j) for i in cluster for j in mesh.vertex_neighbors[i] if j not in cluster}
        if len(exterior)<4 or np.mean(error[list(exterior)]<=support_tol)<.9:
            continue
        repair.extend(cluster)
    if not repair:
        return mesh,0
    v=vertices.copy();idx=np.asarray(repair,dtype=np.int64)
    dv=v[idx]-center;h=dv@axis;rad=dv-h[:,None]*axis
    rho=np.linalg.norm(rad,axis=1);unit=rad/np.maximum(rho[:,None],1e-12)
    # Only outside-rim outliers with positive radius and axial excess
    # are modified here. Interior or wall-only anomalies remain under
    # the preceding local repair algorithm.
    rim=(rho>R+noise)&(np.abs(h)>H+noise)
    if not np.any(rim):
        return mesh,0
    idx=idx[rim]
    v[idx]=center+(np.sign(h[rim])*H)[:,None]*axis+R*unit[rim]
    repaired=trimesh.Trimesh(vertices=v,faces=faces,process=False)
    if not repaired.is_watertight:
        return mesh,0
    repaired.metadata["supported_cylinder_scan"]={
        "axis":axis.tolist(),"center":center.tolist(),"radius_mm":R,"half_height_mm":H,
        "source_support_fraction":best[0][0],"support_tolerance_mm":support_tol,
    }
    return repaired,len(idx)


def denoise_supported_cylinder_scan(mesh: trimesh.Trimesh, max_displacement_mm: float):
    """Bounded projection of an explicitly repaired, measured cylinder scan.

    Classify caps and side by incident source faces. The rim is projected to
    their analytic intersection, not rounded by averaging normals. Refuse
    this specialization when any vertex lacks geometric support, or any
    displacement would exceed the caller's explicit denoising bound.
    """
    model=mesh.metadata.get("supported_cylinder_scan")
    if model is None or max_displacement_mm<=0:
        return None
    v=np.asarray(mesh.vertices,dtype=float)
    faces=np.asarray(mesh.faces,dtype=np.int64)
    a=np.asarray(model["axis"]);c=np.asarray(model["center"])
    R,H=model["radius_mm"],model["half_height_mm"]
    tol=model["support_tolerance_mm"]
    dv=v-c;h=dv@a;rad=dv-h[:,None]*a;rho=np.linalg.norm(rad,axis=1)
    ctr=np.asarray(mesh.triangles_center)-c;ch=ctr@a;cr=ctr-ch[:,None]*a
    rr=np.linalg.norm(cr,axis=1);nr=cr/np.maximum(rr[:,None],1e-12)
    normals=np.asarray(mesh.face_normals)
    cap_top=(abs(ch-H)<tol)&(normals@a>.8)
    cap_bottom=(abs(ch+H)<tol)&(normals@a<-.8)
    side=(abs(rr-R)<tol)&(np.einsum("ij,ij->i",normals,nr)>.8)
    # Every face must belong to a known analytic surface. Treat an
    # unresolved internal hole/chamfer/rib as a reason to decline.
    if not np.all(cap_top|cap_bottom|side):
        return None
    top=np.zeros(len(v),bool);bottom=np.zeros(len(v),bool);wall=np.zeros(len(v),bool)
    top[faces[cap_top].ravel()]=True
    bottom[faces[cap_bottom].ravel()]=True
    wall[faces[side].ravel()]=True
    if np.any(top&bottom) or not np.all(top|bottom|wall):
        return None
    new_h=h.copy()
    new_h[top]=H;new_h[bottom]=-H
    new_r=rho.copy();new_r[wall]=R
    if np.any(wall&(rho<1e-8)):
        return None
    direction=rad/np.maximum(rho[:,None],1e-12)
    new=c+new_h[:,None]*a+new_r[:,None]*direction
    move=np.linalg.norm(new-v,axis=1)
    if np.max(move)>max_displacement_mm+1e-10:
        return None
    result=trimesh.Trimesh(vertices=new,faces=faces,process=False)
    if not result.is_watertight or not result.is_winding_consistent:
        return None
    return result,float(move.max())
