# Crimson Military V13

V13 addresses the 360-degree construction defects identified in V12.

## Geometry and attachment changes

- Rebuilt the cape as a broad, curved panel with depth-axis width, irregular fold flow, fitted shoulder attachment, lining, closed side edges, shoulder seam and hem.
- Cape and dragon vertices now inherit local donor jacket bone weights. The previous clipped torso mapping and single-vertex dragon anchor were removed.
- Chest chains now sample the sash surface and sit 0.0032 units above it; the hip chain follows the trouser surface.
- Replaced the continuous 257-degree lower shell with a front asymmetrical drape and two separate rear coat tails, each with lining and closed edges.
- Added rear center, princess, yoke and waist tailoring seams.
- Rebuilt the dragon brooch with a faceted ruby, raised bezel and prongs, coiled tapered body, profile head and jaw, horns, teeth, scales, claws, scalloped wing membranes and ribs.
- Rebuilt the boots with a shaped cross-section, fuller toe box, ankle/calf shaping, thick outsole, heel, welt, toe seam, shaft seams, cuff, metal eyelets and crossed laces.
- Separated boot leather, sole, laces, metal, ruby, cape and lining atlas regions to prevent red fabric from sharing the boot UV area.

## Offline QA

- 11 DBPF resources parsed.
- 6/6 GEOM resources parsed.
- LOD0 and LOD1: 131,063 vertices and 230,300 triangles per set across two 16-bit slots.
- LOD2 and LOD3: 44,707 vertices and 75,651 triangles per set.
- No invalid indices, degenerate triangles or zero normals.
- All bone-weight sums equal 255.
- Diffuse atlas: 4096 × 8192, 14 mip levels.
- All vertex and triangle-centroid UV samples land on opaque pixels.
- All six GEOMs, diffuse and specular resources differ from V12.

Package SHA256: `0fcc2f1cf4b276d4e73821e144ecafea90cbbcbcfab91fad46efe6855db3b0cf`.

## Remaining validation

The package has not been opened in Sims 4 Studio or tested in-game. Animation deformation, body morphs and final CAS compositing still require game-side validation. Legacy seam/slot-ray records remain empty because their original index tables refer to the replaced topology.