"""Evaluate recorded gameplay evidence for adapters using game-owned JSON hooks."""

_MISSING = object()


def _same_json(actual, expected):
    if isinstance(expected, bool) or isinstance(actual, bool):
        return actual is expected
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and actual.keys() == expected.keys()
                and all(_same_json(actual[key], value) for key, value in expected.items()))
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(_same_json(a, b) for a, b in zip(actual, expected)))
    return actual == expected


def state_confirmed(requested: dict, applied: dict) -> bool:
    if not requested:
        return True
    state = applied.get("state") if isinstance(applied, dict) and applied.get("applied") is True else None
    return isinstance(state, dict) and all(
        key in state and _same_json(state[key], value) for key, value in requested.items())


def _find(state, path: str):
    for part in path.split("."):
        if not isinstance(state, dict) or part not in state:
            return _MISSING
        state = state[part]
    return state


def evaluate(observed: dict, assertions: list, initial: dict, applied: dict, *,
             before: dict | None = None, inputs: list | None = None, evidence: dict | None = None) -> tuple[str, list]:
    rows = []
    for assertion in assertions:
        op = assertion.get("op") if isinstance(assertion, dict) else None
        if op == "equals" and isinstance(assertion.get("path"), str) and "value" in assertion:
            path = assertion["path"]
            expected = assertion["value"]
            actual = _find(observed, path)
            result = "inconclusive" if actual is _MISSING else "passed" if _same_json(actual, expected) else "failed"
            rows.append({"op": op, "path": path, "expected": expected,
                         "observed": None if actual is _MISSING else actual, "status": result})
        elif op == "event_occurred" and isinstance(assertion.get("event"), str):
            event = assertion["event"]
            events = _find(observed, assertion.get("path", "events")) if isinstance(assertion.get("path", "events"), str) else None
            valid = isinstance(events, list)
            rows.append({"op": op, "event": event, "observed": events if valid else None,
                         "status": "inconclusive" if not valid else "passed" if event in events else "failed"})
        elif op in ("compare", "delta") and isinstance(assertion.get("path"), str):
            import math
            import operator

            path = assertion["path"]
            actual = _find(observed, path)
            previous = _find(before or {}, path) if op == "delta" else None
            expected = assertion.get("value")
            compare = {"eq": operator.eq, "lt": operator.lt, "lte": operator.le,
                       "gt": operator.gt, "gte": operator.ge}.get(assertion.get("comparison"))
            values = (actual, expected, previous) if op == "delta" else (actual, expected)
            valid = compare is not None and all(type(value) in (int, float) and math.isfinite(value) for value in values)
            seen = (actual - previous if op == "delta" else actual) if valid else None
            rows.append({"op": op, "path": path, "expected": expected, "observed": seen,
                         "status": "inconclusive" if not valid else "passed" if compare(seen, expected) else "failed"})
        elif op == "event_count" and isinstance(assertion.get("event"), str) and type(assertion.get("value")) is int:
            path = assertion.get("path", "events")
            events = _find(observed, path) if isinstance(path, str) else None
            count = sum(event == assertion["event"] or (isinstance(event, dict) and event.get("name") == assertion["event"])
                        for event in events) if isinstance(events, list) else None
            rows.append({"op": op, "path": path, "event": assertion["event"], "observed": count,
                         "expected": assertion["value"], "status": "inconclusive" if count is None else
                         "passed" if count == assertion["value"] else "failed"})
        elif op == "input_sent" and isinstance(assertion.get("key"), str) and assertion.get("phase") in ("down", "up", "tap"):
            matches = [row for row in inputs or [] if isinstance(row, dict) and isinstance(row.get("key"), str)
                       and row["key"].lower() == assertion["key"].lower() and row.get("phase") == assertion["phase"]
                       and row.get("ok", True) is True]
            rows.append({"op": op, "key": assertion["key"], "phase": assertion["phase"], "observed": matches,
                         "status": "inconclusive" if inputs is None else "passed" if matches else "failed"})
        elif op == "visual":
            rows.append({"op": op, "description": assertion.get("description"), "status": "inconclusive",
                         "reason": "Inspect the recorded frame or video"})
        else:
            rows.append({"op": op, "status": "inconclusive", "reason": "Invalid or unsupported assertion"})
    if evidence:
        for row in rows:
            row["evidence"] = evidence
    if not state_confirmed(initial, applied) or any(row["status"] == "inconclusive" for row in rows):
        return "inconclusive", rows
    if not rows:
        return ("observed" if observed else "inconclusive"), rows
    return ("failed" if any(row["status"] == "failed" for row in rows) else "passed"), rows


def input_plan(plan: dict) -> dict:
    """Translate the v2 input-only plan into the existing recorder request."""
    import math

    from .shared import UnsupportedCapability, checked_options

    if not isinstance(plan, dict) or plan.keys() - {"setup", "steps", "assertions", "recording"}:
        raise ValueError("plan needs setup, steps, assertions and recording fields (each optional)")
    setup = checked_options(plan.get("setup"), "map", "initial_state", "action_bindings", "seed")
    recording = checked_options(plan.get("recording"), "duration", "fps", "width", "height", "out")
    duration = recording.get("duration", 12)
    if type(duration) not in (int, float) or not 0 < duration <= 120:
        raise ValueError("recording.duration must be greater than 0 and at most 120 seconds")
    for field, low, high in (("fps", 1, 60), ("width", 64, 3840), ("height", 64, 2160)):
        if field in recording and (type(recording[field]) is not int or not low <= recording[field] <= high):
            raise ValueError(f"recording.{field} must be an integer between {low} and {high}")
    if not isinstance(setup.get("map", ""), str) or not isinstance(recording.get("out", ""), str):
        raise ValueError("setup.map and recording.out must be strings")
    actions = plan.get("steps", [])
    bindings = setup.get("action_bindings", {})
    if not isinstance(actions, list) or not isinstance(bindings, dict):
        raise ValueError("steps must be a list and action_bindings an object")
    mouse_actions = {"mouse_move", "mouse_click", "mouse_down", "mouse_up", "mouse_hold", "mouse_drag"}
    for step in actions:
        if not isinstance(step, dict) or not isinstance(step.get("action"), str) or not step["action"]:
            raise ValueError("Each step needs an action")
        name = step["action"]
        if name in mouse_actions:
            allowed = {"action", "x", "y", "duration_ms"}
            if name != "mouse_move":
                allowed.add("button")
            if name == "mouse_drag":
                allowed.update({"to_x", "to_y"})
            if step.keys() - allowed:
                raise UnsupportedCapability(f"Unsupported fields for {name}")
            coord_fields = ("x", "y", "to_x", "to_y") if name == "mouse_drag" else ("x", "y")
            for coord in coord_fields:
                value = step.get(coord)
                if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError(f"{name}.{coord} must be a finite viewport fraction in 0..1")
            if name != "mouse_move" and step.get("button", "left") not in {"left", "right", "middle"}:
                raise ValueError(f"{name}.button must be left, right or middle")
        else:
            if step.keys() - {"action", "key", "duration_ms"}:
                raise UnsupportedCapability("This client only supports timed key, mouse, and wait steps")
            if name != "wait":
                key = step.get("key", bindings.get(name))
                if not isinstance(key, str) or not key.strip():
                    raise ValueError(f"Declare a key for action {name!r} in setup.action_bindings or the step")
            if name == "wait" and "key" in step:
                raise ValueError("wait cannot send a key")
        if "duration_ms" in step:
            ms = step["duration_ms"]
            if type(ms) not in (int, float) or not 0 < ms <= duration * 1000 or not math.isfinite(ms):
                raise ValueError("step.duration_ms must be positive and fit within the recording")
    initial = setup.get("initial_state", {})
    assertions = plan.get("assertions", [])
    if not isinstance(initial, dict) or not isinstance(assertions, list):
        raise ValueError("initial_state must be an object and assertions a list")
    if "seed" in setup:
        seed = setup["seed"]
        if type(seed) is not int or ("seed" in initial and not _same_json(initial["seed"], seed)):
            raise ValueError("setup.seed must be an integer matching the game-owned initial_state seed")
        initial = {**initial, "seed": seed}
    scenario = {"actions": actions, "action_bindings": bindings, "initial_state": initial, "assertions": assertions}
    options = {key: value for key, value in recording.items() if key != "out"}
    return {"scenario": scenario, "main_scene": setup.get("map", ""), "output_dir": recording.get("out", ""), **options}


def plan_verdict(result: dict) -> dict:
    state = result.get("playtest_result")
    verdict = ({"passed": "pass", "failed": "fail"}.get(state, "needs_review")
               if result.get("ok") else None)
    return {**result, "verdict": verdict}


def coverage_plan(root, depth):
    """Generate runnable input cases from explicit, observable contract cases."""
    import json

    if depth not in ('smoke', 'full'):
        raise ValueError('depth must be smoke or full')
    path = root / 'mechanic_contract.json'
    if not path.is_file():
        raise ValueError('mechanic_contract.json is required for coverage')
    contract = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(contract, dict):
        raise ValueError('mechanic_contract.json must be an object')
    cases = contract.get('playtest_cases', [])
    if not isinstance(cases, list):
        raise ValueError('playtest_cases must be an array')
    sections = ('commands', 'events', 'input', 'bindings', 'ui')
    declared = set()
    for section in sections:
        entries = contract.get(section, {})
        if isinstance(entries, dict):
            declared.update(f'{section}.{name}' for name in entries)
        elif isinstance(entries, list):
            declared.update(f'{section}.{entry["name"]}' for entry in entries
                            if isinstance(entry, dict) and isinstance(entry.get('name'), str))
    generated, covered, identifiers = [], set(), set()
    for case in cases:
        if (not isinstance(case, dict) or not isinstance(case.get('id'), str)
                or not isinstance(case.get('covers'), list)
                or not all(isinstance(label, str) and label in declared for label in case['covers'])):
            raise ValueError('Each playtest case needs an id and covers entries declared in the contract')
        if not case['id'] or case['id'] in identifiers:
            raise ValueError(f"Empty or duplicate playtest case id: {case['id']!r}")
        identifiers.add(case['id'])
        if depth == 'smoke' and not case.get('smoke', True):
            continue
        plan = case.get('plan')
        input_plan(plan)
        generated.append({'id': case['id'], 'covers': case['covers'], 'plan': plan})
        if plan.get('assertions'):
            covered.update(case['covers'])
    inputs = contract.get('input')
    if isinstance(inputs, dict):
        for name, spec in inputs.items():
            label = f'input.{name}'
            if label in covered or not isinstance(spec, dict) or not isinstance(spec.get('key'), str):
                continue
            assertions = spec.get('assertions', [])
            if not isinstance(assertions, list):
                raise ValueError(f'{label}.assertions must be an array')
            identifier = f'generated:{label}'
            if identifier in identifiers:
                raise ValueError(f'{identifier} is reserved for generated cases')
            plan = {'setup': contract.get('playtest_setup', {}),
                    'steps': [{'action': name, 'key': spec['key'], 'duration_ms': spec.get('duration_ms', 250)}],
                    'assertions': assertions}
            input_plan(plan)
            generated.append({'id': identifier, 'covers': [label] if assertions else [], 'plan': plan})
            if assertions:
                covered.add(label)
    return {'ok': True, 'plans': generated, 'uncovered': sorted(declared - covered),
            'contract': str(path), 'depth': depth,
            'coverage_kind': 'planned'}
