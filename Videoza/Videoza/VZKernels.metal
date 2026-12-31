// Videoza's two Core Image kernels (built with -fcikernel / -cikernel — see MTL_COMPILER_FLAGS and
// MTLLINKER_FLAGS in the project's build settings; loaded by VZKernels in VZRender.swift).
//
// Neither has been compiled or run yet. Each has a fallback that uses only built-in filters or the photo
// editor's own code, so the app works without them (and the file can be taken out of the target whole).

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
// green: downward — the photo editor's ReshapeField), stretched over the picture. A pixel is taken from
// where the point now here came from (first order: the displacement at the pixel itself, which is exact
// enough for the smooth, small moves body and face shaping make).
float4 vzMesh(sampler src, sampler field, float2 size, destination dest) {
    float2 dc = dest.coord();
    float4 f = field.sample(field.transform(dc));
    float2 from = dc - float2(f.r * size.x, -f.g * size.y);
    return src.sample(src.transform(from));
}

}
}
