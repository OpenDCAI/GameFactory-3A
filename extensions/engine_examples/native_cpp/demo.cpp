// Build and run:
//   c++ -std=c++17 -O2 -Wall -Wextra -pedantic demo.cpp -o ring_demo && ./ring_demo
//
// Prints the worked example from the analysis (origin 320,80; target 200,300;
// 12 members; speed 12) and checks it against the expected velocities, the
// documented table entries, and the spacing rules.

#include "ring_danmaku.hpp"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

namespace {

struct Expected {
  int x;
  int y;
};

// From the reconstruction, with the original atan/sine tables lifted out of
// .rdata. If these fail, the header no longer matches the observed rule.
constexpr std::array<Expected, 12> kWorkedExample{{
    {-6, 10},  {-11, 6},  {-12, 0}, {-11, -6}, {-7, -11}, {-1, -12},
    {5, -11},  {10, -7},  {12, -1}, {10, 5},   {6, 10},   {0, 12},
}};

int failures = 0;

void expect(bool condition, const char* what) {
  if (!condition) {
    std::printf("FAIL %s\n", what);
    ++failures;
  }
}

}  // namespace

int main() {
  using ring_danmaku::Vec2;

  // The generated tables must reproduce the entries recorded from the binary.
  expect(ring_danmaku::kAtanRatio[64] == 10, "atan_ratio[64] == 10");
  expect(ring_danmaku::kAtanRatio[128] == 19, "atan_ratio[128] == 19");
  expect(ring_danmaku::kAtanRatio[255] == 32, "atan_ratio[255] == 32");
  expect(ring_danmaku::kSineQuarter[0] == 0, "sine_quarter[0] == 0");
  expect(ring_danmaku::kSineQuarter[16] == 98, "sine_quarter[16] == 98");
  expect(ring_danmaku::kSineQuarter[32] == 181, "sine_quarter[32] == 181");
  expect(ring_danmaku::kSineQuarter[63] == 256, "sine_quarter[63] == 256");
  expect(ring_danmaku::kSineQuarter[64] == 256, "sine_quarter[64] == 256");

  const Vec2 origin{320, 80};
  const Vec2 target{200, 300};
  const std::uint32_t count = 12;
  const std::int32_t speed = 12;

  const std::uint8_t aim = ring_danmaku::angle_to(origin, target);
  std::printf("angle_to(origin, target) = %u (%.1f deg)\n", aim, aim * 360.0 / 256.0);
  expect(aim == 84, "angle_to == 84");

  std::printf("\n i   offset  angle   velocity\n");
  for (std::uint32_t i = 0; i < count; ++i) {
    const std::uint8_t member = ring_danmaku::ring_member_angle(i, count);
    const std::uint8_t angle =
        ring_danmaku::apply_aim_and_rotation(member, true, aim, 0);
    const Vec2 velocity = ring_danmaku::polar(angle, speed);
    std::printf("%2u  %6u  %5u   (%3d, %3d)\n", i, member, angle, velocity.x, velocity.y);
    expect(velocity.x == kWorkedExample[i].x && velocity.y == kWorkedExample[i].y,
           "worked example velocity");
  }

  // Member 0 carries offset 0, so it sits exactly on the aim angle.
  expect(ring_danmaku::aimed_ring_member(0, count, origin, target) == aim,
         "member 0 equals the aim angle");

  // Spacing is integer-truncated and even.
  for (std::uint32_t i = 0; i < count; ++i) {
    expect(ring_danmaku::ring_member_angle(i, count) == (i * 256) / count,
           "ring spacing is (i * 256) / n");
  }

  std::printf("\nspread, count 5, step 12:");
  for (std::uint32_t i = 0; i < 5; ++i) {
    std::printf(" %u", ring_danmaku::spread_member_angle(i, 5, 12));
  }
  std::printf("\nspread, count 4, step 12:");
  for (std::uint32_t i = 0; i < 4; ++i) {
    std::printf(" %u", ring_danmaku::spread_member_angle(i, 4, 12));
  }
  std::printf("\n");

  expect(ring_danmaku::spread_member_angle(0, 5, 12) == 0,
         "odd spread puts a member on the aim line");
  expect(ring_danmaku::spread_member_angle(0, 4, 12) == 6,
         "even spread is offset by half a step");

  if (failures != 0) {
    std::printf("\n%d check(s) failed\n", failures);
    return EXIT_FAILURE;
  }
  std::printf("\nall checks passed\n");
  return EXIT_SUCCESS;
}
