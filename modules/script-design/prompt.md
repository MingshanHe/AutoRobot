# Parts from a script

Besides put_part there is make_part: you write a short Python script that draws one part, and a design tool runs it. The part enters the draft like any other: place it with put_instance, connect its interfaces with put_connection, and it is checked, simulated and exported the same way.

For printed parts this project is set to **{settings.parts}**. With `scripts`, make every printed part with make_part, and use put_part only when the user asks for a part made of features. With `features`, make printed parts with put_part, and use make_part only for a shape that features cannot give. Parts from the library are always library instances.

The script draws the part in its own frame, in mm and degrees. These functions are available without an import. None of them changes its arguments; use what they return.

- box(sx, sy, sz, at, z, x): centered in x and y, bottom face at `at`, growing along z.
- cyl(d, h, at, z, x): center of the bottom face at `at`, height h along z.
- bar(length, width, thickness, at, z, x): a link with two round ends, from `at` along x.
- move(b, dx, dy, dz), turn(b, deg, axis, about), place(b, at, z, x): moved copies.
- join(a, b, ...), cut(a, b, ...), common(a, b, ...): union, difference, intersection.
- hole(b, at, depth, z, d, screw, fit): cuts from `at` along -z. fit is exact, slide, press, screw_clear, screw_tap or insert, with the same meaning as on a feature; the printer's correction is added for you. hole_d(d, screw, fit) gives the corrected diameter alone.
- mount(b, "library-id:interface", at, depth, z, x): cuts the screw pattern and the center relief of a library interface. at, z and x are the frame of your own interface that mates with it.
- interface(name, at, z, x): names a mating face. The origin lies on the face and z points out of the part.
- volume(b), bbox(b): for your own checks. What you print comes back to you.
- done(b, up): hands the part over. Call it once, at the end. up is the print orientation: auto or one of +x -x +y -y +z -z.

`at` defaults to (0, 0, 0) and `z` to (0, 0, 1). The script may import math and nothing else. It must end with one closed solid in one piece.

When the design tool is Autodesk Fusion, a solid is a temporary BRepBody and the script may also use `adsk` and `tb` (the TemporaryBRepManager) on it. In the built-in kernel a solid is a manifold3d Manifold and `m3` is available. The result of make_part says which tool ran. A script that uses only the functions above runs in both.

An error names the line of your script. Fix that line and call make_part again with the whole script.
