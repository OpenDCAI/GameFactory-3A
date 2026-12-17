const FORMAT = 'a3game.save.v1';
const NAME = /^[a-z0-9_-]{1,48}$/;

function validName(value) {
  return typeof value === 'string' && NAME.test(value);
}

function validVersion(value) {
  return Number.isInteger(value) && value >= 1 && value <= 2147483647;
}

function isObject(value) {
  return value !== null && typeof value === 'object' && Object.getPrototypeOf(value) === Object.prototype;
}

function jsonValue(value, depth = 0) {
  if (depth > 48) return false;
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return true;
  if (typeof value === 'number') return Number.isFinite(value);
  if (Array.isArray(value)) return Array.from(value).every(item => jsonValue(item, depth + 1));
  return isObject(value) && Reflect.ownKeys(value).every(key =>
    typeof key === 'string' && Object.prototype.propertyIsEnumerable.call(value, key) && jsonValue(value[key], depth + 1));
}

/** Store game-owned progress in this browser profile for a stable game ID. */
export function createSaveSlots(gameId) {
  if (!validName(gameId)) throw new TypeError('Invalid save game ID');
  const keyFor = slot => `a3game:save:${gameId}:${slot}`;
  return {
    save(slot, state, version = 1) {
      if (!validName(slot)) return { ok: false, error: 'invalid_slot' };
      let serialized;
      try {
        if (!validVersion(version) || !isObject(state) || !jsonValue(state)) {
          return { ok: false, error: 'invalid_state' };
        }
        serialized = JSON.stringify({ format: FORMAT, version, state });
      } catch {
        return { ok: false, error: 'invalid_state' };
      }
      try {
        localStorage.setItem(keyFor(slot), serialized);
      } catch (error) {
        return { ok: false, error: 'storage_error', detail: error.message };
      }
      return { ok: true, slot, version };
    },
    load(slot) {
      if (!validName(slot)) return { ok: false, error: 'invalid_slot' };
      let serialized;
      try {
        serialized = localStorage.getItem(keyFor(slot));
      } catch (error) {
        return { ok: false, error: 'storage_error', detail: error.message };
      }
      if (serialized === null) return { ok: false, error: 'not_found' };
      try {
        const { format, version, state } = JSON.parse(serialized);
        if (format === FORMAT && validVersion(version) && isObject(state) && jsonValue(state)) {
          return { ok: true, slot, version, state };
        }
      } catch {
        // An invalid or truncated document must never become default state.
      }
      return { ok: false, error: 'invalid_save' };
    },
  };
}
