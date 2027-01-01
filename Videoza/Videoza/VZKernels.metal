// Videoza's two Core Image kernels (built with -fcikernel / -cikernel — see MTL_COMPILER_FLAGS and
// MTLLINKER_FLAGS in the project's build settings; loaded by VZKernels in VZRender.swift).
//
// Neither has been compiled or run yet. Each has a fallback that uses only built-in filters or the photo
// editor's own code, so the app works without them (and the file can be taken out of the target whole).
// The mesh warp is tried on a known picture the first time it is wanted (VZKernels.meshWorks) and is only
// used if it moved that picture the way it should.

#include <CoreImage/CoreImage.h>

extern "C" {
namespace coreimage {

// De-fisheye. For each pixel of the straightened picture, where that point is in the lens's picture:
// an equidistant fisheye puts a ray at angle a at radius f·a, a straight (rectilinear) lens at f·tan(a),
// so a point at radius ru of the straight picture comes from radius atan(ru·t)/t, t = 1/f.
// `halfDiag` makes radii fractions of the picture's half diagonal; `scale` < 1 zooms in, > 1 out.
float2 vzLens(float2 center, float halfDiag, float t, float scale, destination dest) {
    float2 d = (dest.coord() - center) / halfDiag * scale;
    float ru = length(d);
    float x = ru * t;
    float k = x > 0.0001 ? atan(x) / x : 1.0;
    return center + d * k * halfDiag;
}

// A mesh warp. `field` is the displacement of each point as fractions of the picture (red: to the right,
// green: downward — the photo editor's ReshapeField), stretched over the picture. It is stored so that it
// survives a working format without negative numbers: 0.5 is "stays put", and the whole 0…1 span is
// -range…+range. `mask` (used when `masked` > 0.5) is white where the person is: only they are moved.
// A pixel is taken from where the point now here came from (first order: the displacement at the pixel
// itself, which is exact enough for the smooth, small moves body and face shaping make).
float4 vzMesh(sampler src, sampler field, sampler mask, float2 size, float range, float masked, destination dest) {
    float2 dc = dest.coord();
    float4 f = field.sample(field.transform(dc));
    float2 d = (f.rg - 0.5) * 2.0 * range;
    float2 shift = float2(d.x * size.x, -d.y * size.y);
    if (masked > 0.5) {
        // The person here, or the person who would be moved to here: a part that grows (hips, a head) has to
        // be let out past its old outline, not cut off at it.
        float here = mask.sample(mask.transform(dc)).r;
        float there = mask.sample(mask.transform(dc - shift)).r;
        shift *= clamp(max(here, there), 0.0, 1.0);
    }
    return src.sample(src.transform(dc - shift));
}

}
}
