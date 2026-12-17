import { BufferGeometry, Float32BufferAttribute, Points, PointsMaterial } from 'three';

// Drive this with the same dt as gameplay, including recorder-driven ticks.
export function createVFX() {
  const active = new Map();

  function stop(effect) {
    if (!active.delete(effect)) return false;
    effect.removeFromParent();
    effect.geometry.dispose();
    effect.material.dispose();
    return true;
  }

  return {
    burst(parent, {
      position, color = 0xffb348, count = 36, size = 0.09, radius = 1,
      duration = 0.45, loop = false,
    } = {}) {
      if (!parent?.isObject3D) throw new TypeError('VFX needs a Three.js Object3D parent');
      if (!Number.isInteger(count) || count < 1 || count > 4096 ||
          ![size, radius, duration].every(value => Number.isFinite(value) && value > 0)) {
        throw new RangeError('Invalid particle count, size, radius or duration');
      }
      const points = [];
      for (let i = 0; i < count; i++) {
        const y = 1 - 2 * (i + 0.5) / count;
        const angle = i * 2.399963229728653;
        const ring = Math.sqrt(1 - y * y);
        const distance = radius * (0.4 + 0.6 * ((i * 37 % 101) / 100));
        points.push(Math.cos(angle) * ring * distance, y * distance, Math.sin(angle) * ring * distance);
      }
      const geometry = new BufferGeometry();
      geometry.setAttribute('position', new Float32BufferAttribute(points, 3));
      const material = new PointsMaterial({ color, size, transparent: true, depthWrite: false });
      const effect = new Points(geometry, material);
      if (position) effect.position.set(...position);
      effect.scale.setScalar(0.05);
      parent.add(effect);
      active.set(effect, { elapsed: 0, duration, loop });
      return effect;
    },

    tick(dt) {
      if (!Number.isFinite(dt) || dt < 0) throw new RangeError('VFX dt must be finite and non-negative');
      for (const [effect, state] of active) {
        state.elapsed += dt;
        if (!effect.parent || (!state.loop && state.elapsed >= state.duration)) {
          stop(effect);
          continue;
        }
        const progress = (state.elapsed % state.duration) / state.duration;
        effect.scale.setScalar(0.05 + 0.95 * progress);
        effect.material.opacity = 1 - progress;
      }
    },

    stop,
    clear() { for (const effect of active.keys()) stop(effect); },
  };
}
