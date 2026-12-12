#ifndef EXTENSIONS_ENGINE_EXAMPLES_NATIVE_CPP_RING_DANMAKU_HPP_
#define EXTENSIONS_ENGINE_EXAMPLES_NATIVE_CPP_RING_DANMAKU_HPP_

// Ring danmaku and aiming on a one-byte angle circle.
//
// The conventions and formulas were recovered from the shipped
// th04-port64 build (MIT, https://github.com/N0zoM1z0/th04); the tables here are
// generated from those formulas at startup rather than copied. See README.md.
//
// Angle unit: one byte per full turn, 0 = +x, 64 = +y (down on screen),
// 128 = -x, 192 = -y, increasing clockwise on screen.

#include <array>
#include <cmath>
#include <cstdint>
#include <stdexcept>

namespace ring_danmaku {

inline constexpr int kSteps = 256;
inline constexpr double kPi = 3.14159265358979323846;

struct Vec2 {
  std::int32_t x = 0;
  std::int32_t y = 0;
};

// round(atan(r / 256) * 64 / (pi / 2)); the shipped build carries this table.
// Reproducing the three documented samples (r = 64, 128, 255) is part of the demo.
inline const std::array<std::uint8_t, kSteps> kAtanRatio = [] {
  std::array<std::uint8_t, kSteps> table{};
  for (int r = 0; r < kSteps; ++r) {
    const double angle = std::atan(static_cast<double>(r) / kSteps);
    table[static_cast<std::size_t>(r)] =
        static_cast<std::uint8_t>(std::lround(angle * 64.0 / (kPi / 2.0)));
  }
  return table;
}();

// round(sin(k * 90 / 64 degrees) * 256) for k in [0, 64]. One quarter is enough:
// cos is the same table evaluated a quarter turn later and folded.
inline const std::array<std::int16_t, 65> kSineQuarter = [] {
  std::array<std::int16_t, 65> table{};
  for (int k = 0; k <= 64; ++k) {
    const double angle = static_cast<double>(k) * (kPi / 2.0) / 64.0;
    table[static_cast<std::size_t>(k)] =
        static_cast<std::int16_t>(std::lround(std::sin(angle) * 256.0));
  }
  return table;
}();

// Angle of (to - from) in [0, 255]. Integer only: divide the smaller leg by the
// larger, look the ratio up, then fix the quadrant.
inline std::uint8_t angle_to(Vec2 from, Vec2 to) {
  const std::int32_t dx = to.x - from.x;
  const std::int32_t dy = to.y - from.y;
  const std::uint32_t adx = static_cast<std::uint32_t>(dx < 0 ? -dx : dx);
  const std::uint32_t ady = static_cast<std::uint32_t>(dy < 0 ? -dy : dy);

  if (adx == 0 && ady == 0) return 0;

  std::uint8_t angle = 0;
  if (adx == ady) {
    angle = 0x20;  // 45 degrees
  } else if (ady > adx) {
    const auto index = static_cast<std::size_t>((static_cast<std::uint64_t>(adx) << 8) / ady);
    angle = static_cast<std::uint8_t>(0x40 - kAtanRatio[index]);
  } else {
    const auto index = static_cast<std::size_t>((static_cast<std::uint64_t>(ady) << 8) / adx);
    angle = kAtanRatio[index];
  }

  if (dx < 0) angle = static_cast<std::uint8_t>(0x80 - angle);
  if (dy < 0) angle = static_cast<std::uint8_t>(0x100 - angle);
  return angle;
}

// Angle and speed to a packed velocity. One quarter-sine table serves both
// components; the result is floor(value / 256) per axis.
inline Vec2 polar(std::uint8_t angle, std::int32_t speed) {
  const auto component = [](std::uint8_t a, bool quarter_shift, std::int32_t speed) {
    const std::uint8_t shifted = static_cast<std::uint8_t>(quarter_shift ? a + 0x40 : a);
    const int index = (shifted & 0x40) ? 64 - (a & 0x3F) : (a & 0x3F);
    std::int32_t value = kSineQuarter[static_cast<std::size_t>(index)];
    if (shifted & 0x80) value = -value;
    // Arithmetic shift; C++20 defines it, and every compiler used here already
    // implements it for signed values on two's-complement targets.
    return (value * speed) >> 8;
  };
  return Vec2{component(angle, true, speed), component(angle, false, speed)};
}

// Evenly spaced member i of an n-member ring: i * 256 / n, truncated.
inline std::uint8_t ring_member_angle(std::uint32_t index, std::uint32_t count) {
  if (count == 0 || index >= count) throw std::out_of_range("ring member outside group");
  return static_cast<std::uint8_t>((static_cast<std::uint64_t>(index) << 8) / count);
}

// Add one aim term to a member angle. Applied to every member, it turns the
// whole ring, so member 0 points at the target and the spacing is preserved.
inline std::uint8_t apply_aim_and_rotation(std::uint8_t base, bool aimed,
                                           std::uint8_t aim, std::uint8_t rotation) {
  return static_cast<std::uint8_t>(base + rotation + (aimed ? aim : 0));
}

inline std::uint8_t aimed_ring_member(std::uint32_t index, std::uint32_t count,
                                      Vec2 origin, Vec2 target) {
  return apply_aim_and_rotation(ring_member_angle(index, count), true,
                                angle_to(origin, target), 0);
}

// Symmetric fan about angle 0. Odd counts put a member on the aim line; even
// counts straddle it.
inline std::uint8_t spread_member_angle(std::uint32_t index, std::uint32_t count,
                                        std::uint32_t step) {
  if (count == 0 || index >= count) throw std::out_of_range("spread member outside group");
  const std::uint32_t offset = (count & 1u) != 0
      ? (((index + 1) >> 1) * step)
      : (((index >> 1) * step) + (step >> 1));
  const std::uint8_t value = static_cast<std::uint8_t>(offset);
  return (index & 1u) != 0 ? static_cast<std::uint8_t>(0x100 - value) : value;
}

}  // namespace ring_danmaku

#endif  // EXTENSIONS_ENGINE_EXAMPLES_NATIVE_CPP_RING_DANMAKU_HPP_
