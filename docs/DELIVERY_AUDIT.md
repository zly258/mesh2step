# STEP delivery and engineering validation

## What the delivery grades mean

The written STEP is independently reopened. A valid individual face is not
a solid. The audit counts unique faces, solids and shells, free and
non-manifold edges (excluding degenerate poles), loose faces and exact
OCCT bounds, and evaluates the source mesh versus delivered tessellation
in both directions. Results are reported separately from fitting and
in-memory reconstruction RMS.

| Grade | Meaning |
|---|---|
| A | Single closed analytic solid, source volume/identity/bounds and sampled bidirectional error within selected limits; no lossy fallback |
| B | Same checks, with a mixture of analytic and non-analytic surfaces |
| C | Readable reference-only output: open shell, triangulated fallback, multiple components not independently matched, error outside threshold, scan repair, or unavailable validation |
| F | Unreadable or invalid STEP |

The bidirectional test uses deterministic area-weighted samples, source
vertices and axis extrema, exact point-to-triangle distances to a
tessellation, and a conservative tessellation allowance. This is **not**
a continuous Hausdorff bound, dimensional inspection, or approval for
manufacturing. Visual meshes may not contain enough information for the
original CAD model to be uniquely reconstructed. Source parts without
known original geometry cannot establish exact CAD fidelity.

A closed, single source-backed shell may be promoted to a solid only
without adding faces or increasing tolerances; a second independent
readback must retain faces, edges, surface types, bounds and area and
match source volume. Assembly and individual editable-region exports are
not implicitly flattened or solidified.

Legacy CLI exit 0 means a structurally readable output was produced, not
that its grade is A/B. Use `--require-verified-solid` for acceptance gates.
Batch summaries count accepted, reference, failed and skipped separately.
Skipped files are unverified. Explicitly reduced/omitted mesh fallback
regions remain reference-only.

## Scan controls

Automatic filling is disabled for normal and precision presets. The
scan preset deliberately opts in. `--repair-holes` and `--remove-spikes`
are explicit CLI options; bound hole diameter and smoothing displacement
via the config. Simple planar boundary loops are triangulated without
fan-capping concave loops, and large, branched and non-planar holes are
refused. No automatic repair can determine whether a genuine opening
should be closed. Scan modifications and the pre-repair mesh are tracked;
where raw geometry is available it is used for final deviation, and
all repaired outputs remain reference-only until manual review. A measured,
closed capped-cylinder scan may receive isolated rim-spike correction only
with at least 98% source point support, both measured caps and actual side
normals. Further optional projection requires every source face to be
classified as a supported cap/side and the measured displacement to stay
within the explicit user limit. An ordinary clean cylinder or unrelated
shape is not silently modified.

## Reproducible public inputs

See [real_benchmark_sources.json](real_benchmark_sources.json) for original
URLs, revisions, source file hashes, licenses and test data metadata.
This is an independent benchmark set, not a claim to have reproduced any
unpublished 24-file test suite:

- 24 original ABB and Yaskawa Motoman ROS-Industrial visual link meshes
  (19 watertight, 5 open in the source metadata; STL coordinates follow
  upstream ROS meter convention). These are real industrial simulation
  geometry, not certified manufacturing CAD. We retain the original bytes.
- Four NIST geometry-only, metric STEP interoperability benchmark parts:
  CTC-01, CTC-02, CTC-04 and FTC-10. These are standard CAD test artifacts,
  not customer production data. The STEP is retained as ground truth, and
  tessellation is explicitly set to 0.02 mm / 0.15 rad. Some exported
  tessellations have open or degenerate triangles; report that separately.

- Five original archived metric industrial/tool CAD components from the
  [NIST Engineering Design Model Repository](https://github.com/usnistgov/engineering-design-models):
  10 mm combination wrench, 5 mm Allen wrench, scanner base, gimbal ring,
  and lens housing. The original STEP is independently retained, and the
  exact derived STL hashes, units and tessellation parameters are pinned.

NIST source models are available without restrictions, without NIST
endorsement of this project: [official download and terms](https://www.nist.gov/ctl/smart-connected-systems-division/smart-connected-manufacturing-systems-group/mbe-pmi-0).
Do not bundle the original robot dataset into the Git repository; download
only the named source assets, verify hashes, and include attribution.

From the candidate repo, run with the same Python/OCP environment for
baseline and candidate:

```bash
python scripts/run_real_mesh_benchmark.py --dataset ros --prepare --input-dir ./real_inputs --out-dir ./candidate_ros
python scripts/run_real_mesh_benchmark.py --dataset ros --input-dir ./real_inputs --out-dir ./baseline_ros --engine-root ../baseline
python scripts/run_real_mesh_benchmark.py --dataset nist --prepare --input-dir ./nist_inputs --out-dir ./candidate_nist
python scripts/run_real_mesh_benchmark.py --dataset nist_industry --prepare --input-dir ./nist_industry_inputs --out-dir ./candidate_industry
```

Use a fresh output directory per run, stable machine/CPU load, and
`--workers 1` for reproducible timing. Baseline and candidate must share
the same input bytes, explicit length-unit selection, preprocessing
configuration, timeout and interpreter. Do not treat a timeout or missing
input as successful; report actual closed solids separately from A/B.

## Region reconstruction safeguards

Speculative loft, sweep, revolution and freeform surfaces must cover the
source region's exact trimmed bounding box and retain its area within a
coarse rejection gate before sewing. This does not relax the final strict
file-based verification. Triangle fallback simplification pins all
boundary vertices and rejects reductions that alter boundary edges,
non-manifold edge counts, component count or Euler characteristic, or
change area excessively. It never samples every Nth triangle. Where a
safe reduction cannot meet a hard reference face budget, conversion
explicitly fails rather than deleting patches. Reference geometry remains
grade C, not editable analytic delivery. Source-oriented triangles are
never flipped against a curved region's aggregate normal. Indexed triangle
patches also retain their native shared vertices and edges. In the bounded
high-density fallback, connected manifold patches are written as shells
so STEP serialization cannot duplicate every internal edge into separate
free boundaries. This does not create new geometry or a solid, and such
outputs remain references, not analytic conversions.

The final audit's exact triangle-distance search evaluates batched AABB
lower bounds and nearest referenced vertex upper bounds. All surviving
triangle candidates are evaluated with exact point-to-triangle distance.
This preserves long-thin triangle accuracy and avoids a per-query Python
heap. Borderline results use successively finer tessellation, retain prior
reverse-direction witnesses, and must still meet the original tolerance
including tessellation allowance.

A second independent, genuinely archived engineering-CAD dataset is
available through NIST's [Engineering Design Model Repository](https://github.com/usnistgov/engineering-design-models):
five CMU metric parts (two tools, scanner base, gimbal ring and lens
housing). All five archived STEP files explicitly define SI millimeters
and were confirmed closed in their source versions; source CAD hashes,
tessellation settings and measured ground truth are in the manifest.
These are separate from the original NIST PMI 4-part benchmark. The
derived tessellation hash can differ across OCCT builds; compare
candidate and baseline using the exact same generated STL bytes.

```bash
python scripts/run_real_mesh_benchmark.py --dataset nist_industry --prepare --input-dir ./nist_industry_input --out-dir ./candidate_industry
```

Automated initial region refinement is shared by CLI, GUI sessions and
per-body assembly processing. Manual region edits are not auto-merged
on refit. An optional config field `recover_coarse_cylinders` can infer
a complete cylindrical band from a partial fitted cylinder and adjacent
co-circular planar facets, only with complete source end-loop evidence.
Default is off because polygonal stock may be intentional. Unrepresentable
cylindrical trims never silently become full barrels.

## Example verification result: original metric CAD

The pinned five NIST Engineering Design Model Repository files were
converted from their derived STL files. Original STEP geometry was not an
input to reconstruction. On the candidate (OCP 8.0.1.2), all five produced
a valid single closed solid; source-mesh grade: four A, one B. Baseline
main at commit `1606f8bb04a33bbce1b85b8e3b5641804ff86d50` produced two A
and three C.

| CAD input | Baseline faces / free edges | Reconstructed faces / free edges | Sampled max mesh-to-STEP or STEP-to-mesh (mm) |
|---|---:|---:|---:|
| Combination wrench | 22 / 0 | 22 / 0 | 0.016300 |
| Allen wrench | 20 / 0 | 20 / 0 | 0.008403 |
| Scanner base | 21 / 0 | 21 / 0 | 0.002539 |
| Gimbal ring | 279 / 55 | 27 / 0 | 0.015379 |
| Lens housing | 709 / 2811 | 75 / 0 | 0.043199 |

These are independent sampled checks, not manufacturing certificates.
The runner additionally compares source CAD and delivered STEP geometry
with 512 deterministic area samples plus vertices per direction, separately
from the reconstruction grade, using two 0.002 mm tessellation allowances.
Do not interpret a reference-only STL conversion as matched original CAD.

## Large-mesh pressure testing

Run the source-pinned pressure harness on Linux using a fresh output
directory. The harness records source SHA-256, input triangle count,
conversion wall time, peak RSS, completed stage timings, and independent
STEP readback. A timeout or memory-limit termination is a failure, even if
a diagnostic STEP file is present:

    python scripts/run_large_stl_benchmark.py --input model.stl --sha256 SOURCE_SHA256 --unit mm --output stress_out --timeout 300 --rss-limit-mib 5000

The source can be highly tessellated and still contain a simple analytic
surface. Exact analytic fits are not rejected solely on triangle count.
For a large **unresolved** surface region, the configurable
`max_speculative_region_faces` (default 150,000 source triangles) bounds
speculative region splitting and fallback construction. An explicit
budget error is safer than dropping triangles or exhausting machine
memory. The source is not overwritten. Increasing the setting can cause
substantial time and memory use and does not guarantee an editable B-Rep.

`--stage-progress` on the convert command emits completed phase times to
stderr, including load/preprocess, segmentation, fitting, region refinement,
regularization/features, reconstruction, export and delivery audit; the
final JSON report includes the same timings. This makes timeouts
diagnosable without treating incomplete files as successful.

Known hard pressure inputs are original ROS-Industrial robot visual STL
links (about 45,000 triangles), NASA public printable rover and Roman
telescope files (384,942 and 544,774 triangles), and lunar terrain (950,000
triangles). These are not original manufacturing CAD. Under bounded tests,
the robot and rover cases timed out, Roman geometry exceeded reference
budget, and lunar terrain exceeded a 5 GiB memory ceiling in a pre-guard
run. These are documented failures, not A/B conversions.

The original NIST archived metric scanner assembly and spectrometer block
provide separate dense CAD-derived tests (116,742 and 143,584 STL triangles).
A source-torus trim defect that initially prevented the block conversion
was corrected through connected toroidal charts preserving the exact
partition of all original triangles. A subsequent result was 1,058 B-Rep
faces, valid STEP readback in 28.4 seconds, still grade C due to open
topology and sampled deviations. Dense assembly outputs also remain
reference-only until per-component identity and solid recovery are verified.

Precise source geometry takes precedence over speculative global snapping:
coaxial and coplanar proposals are rejected when any affected source
surface would be displaced beyond its evidence-backed fit allowance.
Distinct parallel faces or axes are not snapped together merely because
they are close. Clean CAD receives stricter protection; explicitly enabled
scan denoising remains reference-only with its caller's displacement cap.

A second, more finely tessellated NIST gimbal-ring test is an actual
success rather than a repeated synthetic mesh: 141,528 source triangles
(from the archived original CAD at 0.001 mm / 0.04 rad), reconstructed
35 analytic B-Rep faces, one valid closed solid, zero free edges.
Independent source mesh comparison gave a maximum sampled deviation of
0.011941 mm and 0.0669% volume difference; original CAD comparison with
both tessellation allowances gave 0.007678 mm. Conversion wall time was
72.831 s, peak RSS 695.434 MiB under the recorded cloud load.
These metrics are sampled, not exhaustive manufacturing certification.

The 950,000-triangle terrain input was subsequently retested with the
unresolved-region safety guard: 16.9 s and 1,620 MiB peak RSS, explicit
budget refusal identifying 936,624 unresolved source triangles, versus
140 s and 5,082 MiB in the memory-limited pre-guard run. Neither outcome
is a completed inverse conversion.

The source URLs, immutable upstream revisions, input hashes, and explicit
units for the large-model pressure tests are in
[large_benchmark_sources.json](large_benchmark_sources.json). For a
checksum-verified binary STL, run, for example:

```bash
python scripts/run_large_stl_benchmark.py --input <source.stl> --sha256 <manifest_hash> --unit mm --output <fresh_directory> --timeout 300 --rss-limit-mib 2500 --audit-timeout 150
```

The same original NIST lens housing was also tessellated much more finely
(287,650 triangles, 0.001 mm / 0.04 rad). The preliminary conversion was
refused by the reference budget. Source-supported connected coaxial profile
partition recovered the dominant mixed cylinder/cone/torus regions;
subsequent independently read-back output used 889 B-Rep faces, including
19 cylindrical, 4 conical and 8 toroidal faces, in 63.19 seconds with
1,073.32 MiB conversion peak RSS. Sampled deviation was 0.075425 mm from
mesh to STEP and 0.096320 mm in the reverse direction. The 2,718 free
edges, remaining reduced faceted region, and lack of a closed solid
are a **grade C result**, not an accepted mechanical inverse model.

### Freeform and reference safeguards

A circular or elliptical boundary is now accepted only when its **ordered
source contour winds once** around the fitted centre. Dense thin
C-shaped loops no longer become solid disks merely because sorted
angles cover 360 degrees. Plane face area is checked even for small
regions, and a failed simplifying curve is replaced by all observed
polygon vertices on the fitted plane when the resulting face is valid.
Spline fallback also checks deterministic sampled distance in both
directions against the actual source patch; an unsupported smooth
surface is not accepted simply because its area and bounds match.
Any remaining exact triangulated reference patches are explicitly
identified and block A/B delivery. Reference reduction must preserve
source topology **and** sampled source geometry; a failed reduction
retains all triangles or reports a resource budget failure rather than
hiding missing curvature.

The archived NIST five-part industrial cohort on the intermediate
snapshot after these source-contour guards again passed 4 A / 1 B,
all five closed. The 287,650 triangle dense lens, however, exposed a
small false disk (source region area 0.0470 mm², reconstructed disk
1.7937 mm²) and a periodic spindle-torus STEP-readback defect. The
disk recognition error is fixed by the ordered winding and small-face
area checks. Dense, small, highly fragmented parts use one bounded
precision sewing pass rather than progressively expanding tolerance.
Exact rational NURBS conversion is being verified for the problematic
spindle-torus trim. An invalid or open output remains non-accepted.

The eight freely available original organic/freeform STL files chosen
from the pinned Thingi10K archive are identified and attributed in
[organic_benchmark_sources.json](organic_benchmark_sources.json).
They include a digitized hand-carved wooden moose and seven submitted
printable/sculptural designs; these are not CAD ground truth. One
spiral is actually open when parsed, despite the source's metadata.
Use the exact raw bytes, published licences and native STL print
coordinates (assumed millimetres for this test), not a remeshed visual
stand-in. No third-party mesh assets need be committed.

The [scan repair benchmark](../scripts/benchmark_scan_repair.py)
creates ten controlled variants of the five same NIST originals:
small bounded normal-direction noise and measured planar mesh gaps.
The five unmodified inputs remain independent references. These are
simulated defects on genuine geometry, not physical scan measurements.
Preprocessing alone restored the input-mesh watertightness of four of
five gap cases (5/10 to 9/10 overall, with the remaining nonplanar gap
refused); this is **not yet** a closed-STEP recovery rate.

After the source-contour repair and the bounded precision sewing change,
the native spindle-torus output still failed STEP readback (one invalid
periodic trimmed surface). Exact rational NURBS representation of that
measured patch, guarded by local source samples and source area, resolved
the serialization failure. The latest dense lens result was 232 B-Rep
faces (199 planar fitted regions, 19 cylinders, 4 cones, 9 tori,
1 rational B-spline), zero invalid faces, no reduced/faceted reference
regions, 71.17 seconds and 1,064.09 MiB. The two maximum sampled mesh
deviations were 0.030994 and 0.031338 mm, including a separate 0.01 mm
tessellation allowance for acceptance. The surface is still open
(3,088 free edges, no solid), hence still grade C. This is a geometric
fidelity improvement, not a claim of manufacturing-ready topology.

### Source-supported trimmed intersection and delivery safety

A 13,596-triangle hydraulic manifold containing crossing drilled
cylinders initially timed out or exported invalid faces. Source-triangle
angular charts retain the exact fitted cylinder surfaces and all existing
trim boundaries, without inventing caps. A single bounded precision
sewing pass reduced the analytic result to 88 faces and 22 free edges in
20.22 s. A STEP-normalized exact cylinder-cylinder intersection repair,
with source and endpoint witnesses and no newly inferred faces, closed
the remaining two pairs of boundary chains. The final 30.63 s conversion
and a separate readback confirmed 1 valid solid, 28 planes, 60 cylinders,
0 free edges, 0 invalid faces and 0 nonmanifold edges; grade A.
Maximum sampled mesh/STEP distances were 0.012050/0.013173 mm
(with 0.01 mm tessellation allowance). Volume error is 0.01794% against
the source mesh and 0.00008544% against the original reference CAD.
The latter is one controlled source case, not a universal guarantee.

The dense lens housing (287,650 triangles) currently reconstructs 98
trimmed analytic/rational surface faces, rather than 232, with zero
invalid faces and no faceted fallback. One bounded configured sewing
pass reduced the 266.07 s route to 100.73 s without changing the final
geometry or the 295 free edges. Grade C remains appropriate; no claim
of a closed solid.

Input configuration JSON is now actually applied by the CLI; only
explicit command-line STEP schema/style/unit switches override its
values. Test results generated before this correction must not be used
as evidence for explicit scan-repair conversion efficacy.

When sanitization rejects an export, an already existing file is never
mistaken for the new result. An exact source-facet reference can replace
it only after coverage and independent bidirectional readback verification;
the delivery remains grade C. If no valid alternative exists, return the
original error and preserve the existing file. This is not a substitute
for curved surface reconstruction.

Sampling and mesh tessellation are isolated on a geometry copy for
moderate parts, because OCCT meshing can modify native edge
representations. A geometry-copy pass preserves native face topology before independently verified STEP export and source fidelity checks.

For a small difficult organic region, a bounded fallback uses the source
triangles directly as the local height field (barycentric sampling),
fits a true ZPoints B-spline with original projected boundary pcurves,
and rejects folded/overlapping charts. Adaptive source partitioning
retains exact facets only where the source curve fit fails. The real
2,336-triangle Thingi10K dolphin standalone fallback trial retained
all source triangles: 54 B-spline faces cover 53.78% of the source area,
875 exact facets cover the remainder, 929 faces total, zero invalid
faces, sampled errors 0.019525/0.028071 mm, bounds error 0.023429 mm.
The independently read-back artifact is open reference grade C;
71.56 s includes native generation, export and audit. The final CLI
integration only selects this alternate if the actual file preserves
the expected surface count, all source coverage and the deviation gate;
otherwise it continues to the exact source reference. Full end-to-end
integration retest is pending.

For disconnected positive-volume source components, the readback audit
can verify a one-to-one correspondence of source component and STEP
solid using unique placement bounds, signed volume and per-body
bidirectional sampled witnesses. Ambiguous matches, incorrect geometry,
mixed voids/islands and over-budget assemblies remain unverified. The
51-body source drive train and 111-body piping rack still fail strict
deviation/identity checks; this is not an automatic assembly upgrade.

### Verified source-reference safeguards and assembly audits

A valid B-Rep is not necessarily the correct source shape. A gross
bidirectional deviation (>4× maximum or >2× P95) or bounds deviation (>2× requested tolerance), explicit
unrepresented region, or closed body volume difference >5% now triggers
bounded source-reference recovery. This is distinct from the strict A/B
gate. Open or mixed spline/facet fallback is always C. If a safe
candidate cannot be independently verified, the mismatched output is
grade F (diagnostic only), rather than usable reference. CLI, state-based
isolated worker and direct interactive export use the same recovery
function. The worker cannot overwrite an unsafe F audit with C.

The original 1,752-triangle ABB IRB52 wrist (vendor ROS mesh, metric
source coordinates normalized from meters) now reconstructs all four
tiny narrow cylinders as exact source-trimmed analytical faces; 105
faces (79 plane/26 cylinder), 1 closed valid solid, zero invalid/open
edges, sampled two-way max 0.042462/0.042654 mm, independent A. The
previous variant had 128 faces including 27 facet-reference triangles.

Residual exact facets of mixed organic references preserve original
indexed edge connectivity using OPEN_SHELL groups rather than individual
disconnected triangles. The same dolphin hybrid retained the same 929
faces and 54 B-splines/875 exact facets, reducing actual free edges
4006 → 1872, no changed source deviation. A compact-grid experiment
found a spline extrema error of 0.131 mm despite low sampled distances;
the local exact bounding-box gate rejected that chart and corrected
it. The resulting 57-spline/723-facet variant has 54.96% source area
represented by spline charts, 780 faces, 1912 free edges, 0 invalid,
sampled max 0.019525/0.024794 mm, bbox 0.010087 mm. It is still C,
not a closed solid. Timings during concurrent jobs are not comparative.

Scan preprocessing now shares canonical source vertex/face/adjacency
ordering for repaired and unrepaired STL. If denoising did not actually
change the source, the downstream segmentation uses the clean-CAD mode;
a requested but declined repair is not permission to change the
segmentation. Actual noisy Allen wrench and base controls formerly
regressed A→C on a no-op repair; both now produce A with identical
source deviation to raw. A repaired mesh retains its pre-repair
reference and remains manual-verification grade until appropriate.

Explicit assembly conversion independently audits the real normalized
source components, including any deliberately filtered components,
rather than checking only B-Rep topology. Matched positive-volume
components require unique placement/volume plus per-body sampled
geometry. Grossly misplaced/missing source geometry fails; explicit
filtering and over-budget whole-assembly audits remain reference-only.

### Dense real-source case

On the actual NIST scanner assembly source, a 32,836-triangle closed
component contained two compound 8,892-triangle tangent blend regions.
Bounded dense connected source hypotheses recovered three supported
analytic patches per blend (two torus patches and one cylindrical
band), preserving the entire source assignment. The independently
read-back component contains 31 analytic faces (18 planes, 6
cylinders, 3 spheres, 4 tori), one valid closed solid, zero invalid/free
edges, grade A. Maximum sampled source distances 0.013547/0.010346 mm,
source-mesh volume difference 0.03546%; the original CAD solid matched
by bounds differs in volume by only 0.00561%. 101.90 s was observed
under concurrent benchmark load (not a clean timing comparison).

For the largest 35,226-triangle freeform region of another component,
bounded source charts and barycentric grid rasterization reduced the
reference to 49 true trimmed B-spline faces covering 99.78% of the
source area, plus 79 remaining exact triangles: 128 total faces,
zero invalid faces. Actual standalone STEP readback gives max sampled
distances 0.009337/0.043639 mm at 0.01 mm tessellation allowance.
A finer 0.002 mm check measured 0.009491/0.042102 mm; retaining the
coarse reverse witness still stays within the 0.05 mm geometry gate.
The standalone region is deliberately open grade C and is not a
claim of a reconstructed closed body. Source triangles are fully covered.

The complete 116,742-triangle, five-body scanner assembly was
reconstructed and independently read back in the newer dense route:
4 closed solids, 260 output faces including 49 splines, 0 invalid
faces, but the remaining freeform component is open (7,272 free
edges globally). Maximum sampled source-to-STEP error 0.186076 mm
and reverse 0.037470 mm; the assembly does not pass the delivery
tolerance or body identity gate. The tested snapshot labeled it F
diagnostic. It must not be represented as an accepted complete
assembly.

Scan-specific alternate segmentation, if explicitly requested and the
denoiser made no edits, is attempted only after the clean-CAD path
fails strict delivery; preserved A/B outcomes cannot be overwritten.
The alternate must independently demonstrate evidence of improvement;
a closed all-analytic C replacing a faceted C remains C and is only
permitted within the documented source scan noise/deviation band.
Explicit geometric scan repair retains raw-source deviation and
separately verifies the repaired source; a documented spike removal is
not itself a reason to discard an accurate repaired reference.

### Source-indexed spline seams and exact watertight reference

Dense mixed-source charts retain the source mesh boundary identities.
Compatible spline patches use common source-indexed vertices and edges
with explicit surface p-curves, measured boundary residuals, and bounded
tolerances. A shared chart must independently pass its source bounds and
bidirectional sampled checks; a failed chart keeps its original trim.
The combined shape must remain valid, preserve all intended source
patches, and reduce free edges. This is not arbitrary tolerance sewing.

On the actual 35,226-triangle scanner region, the shared candidate has
51 B-splines covering 99.78% of source area and 80 exact residual
triangles. 41 charts share compatible source boundaries. Native and
STEP free edges are 2,726 instead of 4,096 (33.4% reduction); the
delivered geometry is B-Rep valid with no invalid faces, max sampled
bidirectional errors 0.023467/0.029487 mm at 0.01 mm tessellation
allowance, bounds difference 0.027045 mm. It remains open C reference.
An early shared candidate exceeded the source bounds limit and was
rejected. Blindly sewing the independently verified charts also failed
source geometry and was rejected.

When a small complete input (at most 5,000 triangles for this route)
is closed, consistently oriented and consists of one connected source
component, the exact indexed faceted reference may be promoted to a
native solid. This requires zero native free/non-manifold edges, an
oriented valid solid and source volume agreement, with no substituted
geometry. It is still **grade C, exact faceted reference**, not analytic
reconstruction. On an actual ABB IRB6700 piston (source units meters,
normalized to millimeters), all 1,244 original triangles are retained:
one valid solid, zero invalid/free edges, independent STEP readback
relative volume difference 2.55e-13 and sampled maximum 3.91e-9 mm.

Source deviation verification rejects an incomplete tessellation rather
than silently ignoring an unmeshed face; no measurements means unsafe
reference, not zero deviation. Native validity checks reuse one
BRepCheck_Analyzer and query its actual subshape diagnostics; the
shape-taking mesher constructor performs once rather than repeating
the same tessellation. These changes do not loosen any quality gate.

For single-solid export, an otherwise safe but mostly triangular open
reference (>80% triangular planar faces, no B-spline/Bezier surfaces)
can be replaced by a source-exact closed faceted alternative, only
if the unmodified source is a single watertight volume of at most
5,000 triangles and independent STEP checks prove exact geometry,
face count, closure and relative volume difference <=1e-6.
A failed optional alternative keeps the previous reference; useful
analytic or spline output is not replaced merely to inflate solid
counts. This path remains C. The actual ABB piston end-to-end CLI
now delivers 1,244 original facets, one valid closed solid instead
of the previous 813-face open mixed reference with 13 free edges.

For explicitly split assemblies with 2–20 closed positive source
components (at most 150,000 source triangles), a valid but open
output can additionally verify each direct STEP component using
unique source placement bounds and its own sampled bidirectional
distance. The result reports each source component's separate
status, without upgrading a reference assembly to A/B. A gross
component-specific error makes the assembly diagnostic-only, even
if a global sample misses the small component. Ambiguous grouping is
not guessed. For the actual five-component NIST scanner (116,742
triangles), all five components match uniquely, with the open
79,434-triangle component's independent sampled maximum 0.039246
mm at 0.005 mm allowance; other four are solid and each below
0.006 mm sampled maximum. Overall 262 faces, 51 B-splines, 4/5
solids, 4,669 free edges, 0 invalid faces; open grade C.

### Dense turned-surface recovery and trim fidelity

A nearly correct fitted rotation axis may have indistinguishable
tangential-normal support yet destroy compactness in the radial/axial
profile. Candidate ranking now retains only source-evidenced compact
profiles before deduplicating nearby axes. Actual NIST scanner housing
source region (35,226 triangles) recovered 16 exact connected
analytic regions with a 292-point profile and maximum fitted residual
0.000105 mm. In contrast a slightly tilted axis produced 17,373
distinct profile points. The complete source partition and exact fit
checks remain unchanged.

For shallow wavy toroidal winding trim, do not mistake small physical
variation for an exact constant ring. The actual 5,830-triangle torus
region is now one analytic face, valid independent STEP, sampled
maximum 0.000885 mm and bounds difference 0.000186 mm. Cone winding
trims retain ordered source contours in native UV and rotate the seam
to a transverse crossing; sorting/averaging angular values destroyed
backtracking at an actual cut. Five cone regions independently passed
source sampling (max ≤0.02126 mm). Multiple source chart holes also
retain their signed UV boundaries; no filling or synthetic hole.

Complete source housing (79,434 triangles): 82 CAD faces
(40 planes, 26 cylinders, 9 tori, 5 cones, 1 surface of revolution,
1 sphere), zero invalid faces. No B-spline or reduced facet
fallback. Actual independent STEP delivery sampled maxima
0.036081/0.039852 mm with 0.01 mm tessellation allowance, 4,940
free edges, C (open reference, not a closed solid). Observed
conversion 37.27 s on the test computer; do not compare wall-clock
with earlier concurrently loaded tests as a controlled performance
measurement. The previous source-supported spline fallback had
49 B-splines and visible chart seams. The latest analytic output
visually improves the smooth curved shape without using display
smoothing to hide it.

A bounded precision topology alternative for verified, open dense
analytic parts attempts sewing with fixed tolerance ≤0.001 mm on a
copy, then native checking/fix. If one to three sewn faces are invalid,
only uniquely matching originals (native type, bounds and area)
may be restored. No source face is removed. The entire exported STEP
must independently remain valid, retain the exact count and surface
types, decrease free edges, and satisfy the same raw-source geometry
tolerance. This is a topology-only alternate, not a solid claim.
On the 82-face scanner housing, initial narrow sewing reduced
4,940 to 406 free edges but produced 57 invalid faces and was rejected.
Restoring the one still-invalid cone after bounded native repair
gave 1,068 free edges, zero invalid faces, identical face type counts,
and independent source distances 0.036081/0.039075 mm with 0.01 mm
allowance. It is still C, not a closed solid.

Grossly mismatching readbacks of an unmodified watertight source
can use the existing bounded 12,000-triangle emergency exact
reference budget; optional replacement of a safe open faceted C
reference remains limited to 5,000. On the actual Motoman GP12 base,
all 9,230 source triangles are retained as one valid closed faceted
solid; independent max sampled error <1e-9 mm, zero free edges.
On the actual ABB IRB6640 wrist all 10,000 source facets are retained
as four valid closed shells, zero free edges, max sampled error
<1e-9 mm, but no solid claim (source has three positive shells and
an inward cavity; no guessed containment). Both are C exact-reference
results, not analytical recovery.

On the latest full 116,742-triangle scanner assembly run, the source
profile / cone and torus trim improvements reduced 262 CAD faces
(including 51 fitted splines) to 142 mostly analytic faces. Four of
five components are closed, zero invalid faces, all five component
geometry checks pass, overall maximum sampled distance 0.038733 mm at
0.01 mm allowance. The assembly remains C with one open component.

### Optional bounded reduced-reference fallback

By default the analytic-first engine and source-exact reference policy
are unchanged. The existing optional desktop VTK installation can be
used by an explicit `enable_verified_reduced_reference` configuration
or the `convert --verified-reduced-reference` option, only as a
source-verified reduced faceted C fallback. It is not required by the
headless core installation. The option does not bypass a successful
analytic or exact-reference result. A deliberately requested
`safe_mode: true` together with this opt-in also permits a large
single-body or assembly prototype to use a bounded verified reference
before speculative native reconstruction; it must still pass actual
STEP source readback.

Eligibility: one original unrepaired closed, consistently oriented
positive-volume source component, at most 150,000 source triangles,
reduced to at most 12,000. Every original and reduced vertex, unique
edge midpoint and triangle centroid is checked against the other
triangle surface using exact nearest-triangle queries, reserving the
delivery tessellation allowance. Closed topology, signed volume
difference ≤1%, source bounds and independently re-read STEP source
deviation are all checked. Results explicitly report original and
reduced triangle counts, evidence and grade C. No claim of original
triangle retention or analytic reconstruction is made. Absence of VTK,
unsupported topology or a failed bound leaves the previous recovery
policy unchanged.

For explicit assemblies, an original inward shell must not be
silently turned into positive material by orientation normalization.
Such a source component stays an exact inward shell reference, without
guessing which positive material contains it. Mixed/reduced reference
assemblies require unique direct STEP placement matching and
independent sampled geometry for every source component; inward
source shells must read back with negative signed volume, zero free
edges and no positive solid. Unverified explicit mixed-reference
assemblies are diagnostic F, not successful solids.

Explicit safe-mode reference assemblies also check each prototype's
source bounds and sampled fidelity before committing time to a large
export. A failed prototype may use a complete exact source-facet rescue
or the same bounded verified reduction; a passing analytic candidate
is retained. Independent final per-placement STEP checks are mandatory.
Inward references retain each raw shell, not approximate instances of
a neighbor, because even tiny differences can change signed volume.

For repeated native STEP instances, the readback topology pass may
validate one prototype per TShape and orientation only after proving
rigid locations and additive located-face/edge/shell/solid counts.
This avoids redundant native validity checks but recomputes assembly
bounds and measures source fidelity for every individual placement.
When a 12,000-face reduction cannot meet the source gate, an explicitly
requested safe assembly may preserve all facets of a closed original
component up to 25,000 triangles instead. It must pass exact coverage,
native solid and independent STEP source checks; the default emergency
solid budget remains 12,000 and the grade remains C.
Assembly body reports distinguish attempted fitting statistics from
the delivered reference_kind (exact source facets, reduced source
facets, or inward source shell). An empty/zero fitting metric on a
reference is not a successful analytic fit. The final STEP audit
remains the authority on native surface and solid counts.
The explicit exact-source path retains genuine small nondegenerate
triangles based on minimum altitude above native kernel confusion,
rather than rejecting them on an absolute area cutoff. Every triangle,
native topology, volume and final geometric tolerance remain checked.
For a passing but predominantly faceted and open positive-volume
prototype of at most 12,000 source triangles, a complete exact closed
C reference may be preferred; smooth analytic/NURBS candidates are
retained. This does not change default analytic behavior.

The exact positive-volume closed-source fallback may defer one redundant
native shell check until a complete native solid audit. Eligibility
requires a single outward closed source component and every original
triangle, within the existing source budget. Native edge pairing,
complete face coverage, shell closure, orientation and volume must
pass. If the solid audit fails, the builder repeats the original
native-validated shell packing path. No unchecked trial is returned,
and independent STEP readback and grade C still apply. Open or inward
source shells never use this deferred-validation optimization.

Final whole-file geometry verification supplements the existing area and
vertex samples with spatially distributed triangle interior witnesses.
Small meshes check every centroid up to the witness budget; larger
meshes select small- and large-area triangles per occupied spatial
cell. The original source, final native STEP tessellation, and finer
readback tessellations retain their existing samples. The report records
the added witness counts. This helps detect small missing details and
triangle-interior errors but is still sampled, not continuous Hausdorff
distance; the same strict tolerance and tessellation allowance apply.

Independent component and cavity audits also include bounded source and
STEP triangle-interior witnesses; whole-assembly sampling does not
replace placed-component checks.

A source-backed single closed shell may be promoted only without
inventing faces or increasing tolerances. If STEP serialization changes
native volume more than the roundtrip mass check, the alternative must
preserve native face/edge counts and surface types, pass the existing
small direct roundtrip geometry tolerance, improve agreement with the
original source volume, and pass complete independent final A/B source
verification before the original file can be replaced. Failed trials
leave the original unchanged. The already verified final audit is
reused rather than rereading the same candidate a second time.

## Source resolution conflicts and planar reference fallbacks

A low residual on the original vertices is not proof that a fitted
circle/cylinder preserves the original triangular surface. A measured
source ring may have very long chords: compare the circle hypothesis
against the observed chord midpoints and compare the cylinder against
every source triangle interior witness. Resolution conflicts are
recorded separately from feature candidates in the actual JSON audit;
they do not certify nominal design intent. The user-configured
engineering tolerance is unchanged. In particular, the source polygon
may have been intentional, and a nominal circle is not assumed.

When a bounded clean positive closed mesh contains a confirmed coarse
source conflict, a source-indexed planar grouping may be tried as an
alternative to the one-native-face-per-source-triangle emergency
reference. Only connected, same-oriented triangles on a measured
plane can group. Exact outer and inner source boundaries remain;
every original source triangle has explicit coverage and every
rejected group falls back to its complete source triangles. The
native solid and independent final STEP must preserve topology,
volume (relative difference <= 1e-6) and measured source geometry
(to the much tighter 1e-5 mm reference check as well as the user
tolerance). A failed trial leaves the ordinary exact reference path.
This representation remains **C**, never a successful analytic
reverse engineering result. All original source conflicts remain
visible in the final audit and feature sidecar.

A genuinely tiny source planar region is checked by relative physical
area; the former absolute 2e-5 mm² floor could accept a near-zero-area
two-edge face and make native STEP tessellation impossible. Retry the
observed source contour and fall back to complete source facets if
required. Likewise a poorly constrained torus much larger than its
source patch and with source fit error outside tolerance must pass a
strict actual trim witness; if the source-supported smooth alternate
fails, retain the complete original region, not a reduced or guessed
torus.

### Strict CLI JSON stream and source-cylinder witness

For `mesh2step convert --json` and `mesh2step convert --assembly`, stdout
is one UTF-8 JSON document. Configuration messages, stage timings,
kernel diagnostics and delayed native diagnostic flushes go to stderr.
Consume stdout directly with a JSON parser; do not remove arbitrary log
lines or infer success from process exit code alone. The report's actual
STEP audit and A/B/C/F delivery grade remain authoritative.

`cylinder_candidate_rejections` is distinct from
`source_resolution_conflicts`. It records an observed mesh vertex, edge
midpoint or triangle centroid that exceeds the requested distance from a
specific fitted supporting cylinder. The radial range also supplies a
lower bound for any radius with that **same fitted axis**. This is not
proof of the original design's nominal cylinder, and does not rule out
different axes, planar machining or source-supported freeform repairs.
When a chart fallback would reuse exactly the same invalid support
cylinder, it can reject that candidate before creating expensive native
p-curves. Other reconstruction paths and independent final geometry gates
remain unchanged.
