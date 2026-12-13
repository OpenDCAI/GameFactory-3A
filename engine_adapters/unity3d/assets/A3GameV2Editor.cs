using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEditor.Events;
using UnityEngine.Events;
using System.Reflection;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

public static class A3GameV2Editor
{
    [Serializable] class Entry
    {
        public string asset, name, role;
        public float[] location, rotation, scale;
    }

    [Serializable] class Request
    {
        public string operation, target, kind, material, child, socket, shape, body, axis;
        public string effect, label, attach_to, script_class, component, member;
        public string[] references, mesh_targets;
        public Entry[] actions, instances;
        public float[] scale, location;
        public int limit;
    }

    [Serializable] class Item
    {
        public string resource_id, type, guid;
        public string[] clips, bones, material_slots;
    }

    [Serializable] class Receipt
    {
        public bool ok, not_verified, truncated, stopped;
        public string error, result, handle, scope;
        public int confirmed;
        public string[] placed, missing;
        public Item[] items;
    }

    static void Require(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    static string AssetPath(string path)
    {
        Require(!string.IsNullOrEmpty(path) && path.StartsWith("Assets/") &&
                path.Split('/').All(part => part != ".." && part != "." && part != "") &&
                !path.Contains("\\"), "Expected an Assets/ path: " + path);
        return path;
    }

    static T Load<T>(string path) where T : Object
    {
        var value = AssetDatabase.LoadAssetAtPath<T>(AssetPath(path));
        Require(value != null, "Expected " + typeof(T).Name + " at " + path);
        return value;
    }

    static Scene Open(string path)
    {
        AssetPath(path);
        Require(path.EndsWith(".unity", StringComparison.Ordinal), "Expected a .unity scene");
        Require(File.Exists(path), "Scene does not exist: " + path);
        Load<SceneAsset>(path);
        return EditorSceneManager.OpenScene(path, OpenSceneMode.Single);
    }

    static void Save(Scene scene, string path)
    {
        EditorSceneManager.MarkSceneDirty(scene);
        Require(EditorSceneManager.SaveScene(scene, path), "Could not save scene " + path);
        AssetDatabase.SaveAssets();
    }

    static Transform Find(Scene scene, string path)
    {
        var parts = path.Split('/');
        IEnumerable<Transform> matches = scene.GetRootGameObjects().Select(obj => obj.transform);
        for (int i = 0; i < parts.Length; i++)
        {
            string name = parts[i];
            matches = matches.Where(item => item.name == name).ToArray();
            if (i + 1 < parts.Length) matches = matches.SelectMany(item => item.Cast<Transform>());
        }
        var found = matches.ToArray();
        Require(found.Length == 1, "Expected one scene object at " + path + ", found " + found.Length);
        return found[0];
    }

    static (Scene, Transform, string) Target(string target)
    {
        var parts = target.Split(new[] { "::" }, StringSplitOptions.None);
        Require(parts.Length == 2 && parts[1].Length > 0, "Use Assets/Scene.unity::Root/Child");
        var scene = Open(parts[0]);
        return (scene, Find(scene, parts[1]), parts[0]);
    }

    static Vector3 Vector(float[] data) => new Vector3(data[0], data[1], data[2]);
    static GameObject Place(GameObject source, Scene scene)
    {
        var instance = PrefabUtility.InstantiatePrefab(source, scene) as GameObject;
        Require(instance != null, "Failed to instantiate prefab: " + source.name);
        return instance;
    }

    static void Material(Request request, Receipt receipt)
    {
        var material = Load<Material>(request.material);
        var groups = request.mesh_targets.GroupBy(target => target.Split(new[] { "::" }, StringSplitOptions.None)[0]);
        foreach (var group in groups)
        {
            var scene = Open(group.Key);
            var paths = group.Select(target => target.Contains("::") ? target.Substring(group.Key.Length + 2) : null).ToArray();
            Func<Scene, Renderer[]> find = current => paths.SelectMany(path => path == null
                ? current.GetRootGameObjects().SelectMany(root => root.GetComponentsInChildren<Renderer>(true))
                : Find(current, path).GetComponentsInChildren<Renderer>(true)).Distinct().ToArray();
            var renderers = find(scene);
            Require(renderers.Length > 0 && renderers.All(item => item.sharedMaterials.Length > 0), "No material slots at target");
            foreach (var renderer in renderers)
                renderer.sharedMaterials = Enumerable.Repeat(material, renderer.sharedMaterials.Length).ToArray();
            Save(scene, group.Key);
            EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            var reopened = find(Open(group.Key));
            Require(reopened.Length == renderers.Length && reopened.All(item => item.sharedMaterials.All(slot => slot == material)),
                    "Material readback failed");
            receipt.confirmed += reopened.Length;
        }
    }

    static void Animation(Request request, Receipt receipt)
    {
        var (scene, target, path) = Target(request.target);
        var animator = target.GetComponent<Animator>();
        Require(animator != null, "Target needs an Animator");
        var clips = request.actions.Select(row =>
        {
            var parts = row.asset.Split(new[] { "::" }, StringSplitOptions.None);
            var candidates = AssetDatabase.LoadAllAssetsAtPath(AssetPath(parts[0])).OfType<AnimationClip>()
                .Where(clip => !clip.name.StartsWith("__preview__") && (parts.Length == 1 || parts[1] == clip.name)).ToArray();
            Require(candidates.Length == 1, "Select a unique clip with Assets/File.fbx::ClipName");
            var value = candidates[0];
            Require(!value.legacy, "Legacy AnimationClip cannot be used by an AnimatorController");
            if (value.humanMotion)
                Require(animator.avatar != null && animator.avatar.isValid && animator.avatar.isHuman, "Clip requires a valid Humanoid Avatar");
            else
                Require(AnimationUtility.GetCurveBindings(value).Concat(AnimationUtility.GetObjectReferenceCurveBindings(value))
                    .All(binding => binding.path == "" || target.Find(binding.path) != null), "Clip curve paths do not match the rig");
            return value;
        }).ToArray();
        var destination = AssetDatabase.GenerateUniqueAssetPath(Path.ChangeExtension(path, ".controller"));
        var controller = AnimatorController.CreateAnimatorControllerAtPath(destination);
        var graph = controller.layers[0].stateMachine;
        for (int i = 0; i < clips.Length; i++)
        {
            var state = graph.AddState(request.actions[i].name);
            state.motion = clips[i];
            if (i == 0) graph.defaultState = state;
        }
        animator.runtimeAnimatorController = controller;
        Save(scene, path);
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var (_, reopened, _) = Target(request.target);
        Require(reopened.GetComponent<Animator>().runtimeAnimatorController == controller &&
                controller.layers[0].stateMachine.states.Select(state => state.state.motion).SequenceEqual(clips),
                "Animator controller readback failed");
        receipt.confirmed = clips.Length;
        receipt.result = destination;
    }

    static void EditObject(Request request, Receipt receipt)
    {
        var (scene, target, path) = Target(request.target);
        switch (request.operation)
        {
            case "bind_attachment":
                var sockets = target.GetComponentsInChildren<Transform>(true).Where(item => item.name == request.socket).ToArray();
                Require(sockets.Length == 1, "Expected one bone named " + request.socket);
                var child = Place(Load<GameObject>(request.child), scene);
                child.transform.SetParent(sockets[0], false);
                break;
            case "bind_collision":
                var type = request.shape == "box" ? typeof(BoxCollider) : request.shape == "sphere" ? typeof(SphereCollider) : typeof(CapsuleCollider);
                var collider = (Collider)target.GetComponent(type);
                if (collider == null) collider = (Collider)target.gameObject.AddComponent(type);
                collider.isTrigger = request.body == "trigger";
                var rigidbody = target.GetComponent<Rigidbody>();
                if (request.body == "dynamic" && !rigidbody) rigidbody = target.gameObject.AddComponent<Rigidbody>();
                if (rigidbody) rigidbody.isKinematic = request.body != "dynamic";
                break;
            case "bind_transform":
                if (!string.IsNullOrEmpty(request.axis))
                {
                    var axes = new Dictionary<string, float> { { "+Z", 0 }, { "-Z", 180 }, { "+X", 90 }, { "-X", -90 } };
                    if (!axes.TryGetValue(request.axis, out float yaw)) throw new NotSupportedException("Unity ground axes are +X, -X, +Z and -Z");
                    target.localRotation = Quaternion.Euler(0, yaw, 0);
                }
                if (request.scale != null && request.scale.Length > 0) target.localScale = Vector(request.scale);
                break;
        }
        Save(scene, path);
        receipt.confirmed = 1;
    }

    static void ScenePlace(Request request, Receipt receipt)
    {
        var assets = request.instances.Select(row =>
        {
            if (!string.IsNullOrEmpty(row.asset)) return Load<GameObject>(row.asset);
            if (row.role != "spawn") throw new NotSupportedException("An asset is required except for role=spawn");
            return null;
        }).ToArray();
        var scene = Open(request.target);
        receipt.placed = request.instances.Select((row, index) =>
        {
            var instance = assets[index] ? Place(assets[index], scene) : new GameObject("PlayerSpawn");
            if (!string.IsNullOrEmpty(row.role)) instance.name = row.role;
            instance.transform.SetPositionAndRotation(Vector(row.location), Quaternion.Euler(Vector(row.rotation)));
            instance.transform.localScale = Vector(row.scale);
            return instance.name;
        }).ToArray();
        Save(scene, request.target);
        receipt.confirmed = receipt.placed.Length;
    }

    static Component ComponentAt(Transform target, string name)
    {
        var matches = target.GetComponents<Component>().Where(value => value &&
            (value.GetType().Name == name || value.GetType().FullName == name)).ToArray();
        Require(matches.Length == 1, "Expected exactly one component of type " + name);
        return matches[0];
    }

    static UnityEvent EventAt(Component source, string name)
    {
        const BindingFlags flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        var field = source.GetType().GetField(name, flags);
        Require(field != null && !field.IsNotSerialized &&
                (field.IsPublic || field.IsDefined(typeof(SerializeField), true)), "Select a serialized UnityEvent field");
        var evt = field.GetValue(source) as UnityEvent;
        Require(evt != null, "Use an initialized UnityEvent with no arguments");
        return evt;
    }

    static Transform EffectTarget(Scene scene, string path, string scenePath)
    {
        Require(path.StartsWith(scenePath + "::", StringComparison.Ordinal), "Event and effect must be in the same scene");
        return Find(scene, path.Substring(scenePath.Length + 2));
    }

    static UnityAction Playback(Transform transform, string kind)
    {
        var names = new Dictionary<string, string> {
            { "audio", "AudioSource" }, { "video", "VideoPlayer" }, { "particles", "ParticleSystem" },
        };
        var target = ComponentAt(transform, names[kind]);
        var play = target.GetType().GetMethod("Play", Type.EmptyTypes);
        Require(play != null, "Effect component has no parameterless Play()");
        return (UnityAction)Delegate.CreateDelegate(typeof(UnityAction), target, play);
    }

    static int ListenerCount(UnityEvent evt, UnityAction listener)
    {
        return Enumerable.Range(0, evt.GetPersistentEventCount()).Count(i =>
            evt.GetPersistentTarget(i) == (Object)listener.Target && evt.GetPersistentMethodName(i) == listener.Method.Name &&
            evt.GetPersistentListenerState(i) != UnityEventCallState.Off);
    }

    static void EventBinding(Request request, Receipt receipt)
    {
        var (scene, target, path) = Target(request.target);
        var source = ComponentAt(target, request.component);
        var evt = EventAt(source, request.member);
        var listener = Playback(EffectTarget(scene, request.child, path), request.kind);
        if (ListenerCount(evt, listener) == 0) UnityEventTools.AddPersistentListener(evt, listener);
        EditorUtility.SetDirty(source);
        if (PrefabUtility.IsPartOfPrefabInstance(source))
            PrefabUtility.RecordPrefabInstancePropertyModifications(source);
        Save(scene, path);
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var (reopened, root, _) = Target(request.target);
        var stored = EventAt(ComponentAt(root, request.component), request.member);
        var effect = Playback(EffectTarget(reopened, request.child, path), request.kind);
        Require(ListenerCount(stored, effect) > 0, "Persistent UnityEvent listener readback failed");
        receipt.confirmed = 1;
    }

    static void Theme(Request request, Receipt receipt)
    {
        var (scene, target, path) = Target(request.target);
        var resources = request.actions.Select(row =>
        {
            var source = Load<Object>(row.asset);
            return source is Texture2D ? ((Object)AssetDatabase.LoadAssetAtPath<Sprite>(row.asset) ?? source) : source;
        }).ToArray();
        using (var serialized = new SerializedObject(ComponentAt(target, request.component)))
        {
            for (int i = 0; i < resources.Length; i++)
            {
                var slot = serialized.FindProperty(request.actions[i].name);
                Require(slot != null && slot.propertyType == SerializedPropertyType.ObjectReference, "Invalid resource slot: " + request.actions[i].name);
                if (resources[i] is Sprite sprite)
                {
                    slot.objectReferenceValue = sprite;
                    if (slot.objectReferenceValue != sprite) slot.objectReferenceValue = Load<Texture2D>(request.actions[i].asset);
                    resources[i] = slot.objectReferenceValue;
                    Require(resources[i] != null, "Incompatible sprite or texture slot");
                }
                else
                {
                    slot.objectReferenceValue = resources[i];
                    Require(slot.objectReferenceValue == resources[i], "Incompatible resource slot: " + request.actions[i].name);
                }
            }
            serialized.ApplyModifiedPropertiesWithoutUndo();
        }
        Save(scene, path);
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var (_, reopened, _) = Target(request.target);
        using (var stored = new SerializedObject(ComponentAt(reopened, request.component)))
        {
            for (int i = 0; i < resources.Length; i++)
                Require(stored.FindProperty(request.actions[i].name).objectReferenceValue == resources[i], "UI resource readback failed");
        }
        receipt.confirmed = resources.Length;
    }

    static bool ReferenceExists(string reference)
    {
        var parts = reference.Split(new[] { "::" }, StringSplitOptions.None);
        string path = AssetPath(parts[0]);
        var value = AssetDatabase.LoadMainAssetAtPath(path);
        if (value == null || parts.Length > 2) return false;
        if (parts.Length == 1) return true;
        if (value is SceneAsset)
        {
            try { Find(Open(path), parts[1]); return true; }
            catch (InvalidOperationException) { return false; }
        }
        return AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().Any(clip => clip.name == parts[1]);
    }

    static void List(Request request, Receipt receipt)
    {
        var rows = new List<Item>();
        foreach (var path in AssetDatabase.GetAllAssetPaths().Where(path => path.StartsWith("Assets/")).OrderBy(path => path, StringComparer.Ordinal))
        {
            var main = AssetDatabase.LoadMainAssetAtPath(path);
            if (main == null || main is DefaultAsset || main is MonoScript) continue;
            var clips = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().Where(clip => !clip.name.StartsWith("__preview__")).ToArray();
            var obj = main as GameObject;
            var rigs = obj ? obj.GetComponentsInChildren<SkinnedMeshRenderer>(true) : Array.Empty<SkinnedMeshRenderer>();
            string type = main.GetType().Name;
            bool matches;
            switch (request.kind)
            {
                case "": matches = true; break;
                case "mesh": matches = obj && obj.GetComponentInChildren<MeshFilter>(true); break;
                case "avatar": matches = rigs.Length > 0; break;
                case "motion": matches = clips.Length > 0; break;
                case "scene": matches = main is SceneAsset; break;
                case "texture": case "image": matches = main is Texture; break;
                case "material": matches = main is Material; break;
                case "audio": matches = main is AudioClip; break;
                case "video": matches = type == "VideoClip"; break;
                case "font": matches = main is Font; break;
                case "data": matches = main is TextAsset; break;
                case "vfx": matches = type == "VisualEffectAsset" || (obj && IsEffect(obj)); break;
                default: matches = false; break;
            }
            if (!matches) continue;
            if (rows.Count == request.limit) { receipt.truncated = true; break; }
            rows.Add(new Item { resource_id = path, type = type, guid = AssetDatabase.AssetPathToGUID(path),
                clips = clips.Select(clip => clip.name).ToArray(), bones = rigs.SelectMany(rig => rig.bones).Where(bone => bone)
                    .Select(bone => bone.name).Distinct().ToArray(),
                material_slots = obj ? obj.GetComponentsInChildren<Renderer>(true).SelectMany(renderer => renderer.sharedMaterials)
                    .Select(material => material ? material.name : "").ToArray() : Array.Empty<string>() });
        }
        receipt.items = rows.ToArray();
    }

    static bool IsEffect(GameObject obj) => obj.GetComponentsInChildren<Component>(true)
        .Any(component => component != null && (component.GetType().Name == "ParticleSystem" || component.GetType().Name == "VisualEffect"));

    static void Spawn(Request request, Receipt receipt)
    {
        if (!request.effect.StartsWith("Assets/")) throw new NotSupportedException("Export the particle preset as a prefab and supply its Assets/ path");
        var prefab = Load<GameObject>(request.effect);
        Require(IsEffect(prefab), "Prefab has no ParticleSystem or VisualEffect");
        var scene = Open(request.target);
        var parent = string.IsNullOrEmpty(request.attach_to) ? null : Find(scene, request.attach_to);
        var instance = Place(prefab, scene);
        instance.name = "A3VFX_" + Guid.NewGuid().ToString("N");
        if (parent) instance.transform.SetParent(parent, false);
        else instance.transform.position = Vector(request.location);
        Save(scene, request.target);
        string hierarchy = request.attach_to;
        receipt.handle = request.target + "::" + (string.IsNullOrEmpty(hierarchy) ? "" : hierarchy + "/") + instance.name;
        receipt.scope = "editor_scene";
    }

    public static void Run()
    {
        var receipt = new Receipt();
        try
        {
            var args = Environment.GetCommandLineArgs();
            var request = JsonUtility.FromJson<Request>(File.ReadAllText(args[Array.IndexOf(args, "-a3gameV2Request") + 1]));
            switch (request.operation)
            {
                case "exec":
                    var script = AppDomain.CurrentDomain.GetAssemblies().Select(assembly => assembly.GetType(request.script_class)).FirstOrDefault(type => type != null);
                    Require(script != null, "Editor script did not compile");
                    receipt.result = (string)script.GetMethod("Run").Invoke(null, null);
                    break;
                case "references":
                    receipt.missing = request.references.Where(path => !ReferenceExists(path)).ToArray();
                    break;
                case "list": List(request, receipt); break;
                case "bind_material": Material(request, receipt); break;
                case "bind_animation_set": Animation(request, receipt); break;
                case "bind_attachment": case "bind_collision": case "bind_transform": EditObject(request, receipt); break;
                case "bind_event": EventBinding(request, receipt); break;
                case "bind_ui_resources": Theme(request, receipt); break;
                case "scene_place": ScenePlace(request, receipt); break;
                case "spawn": Spawn(request, receipt); break;
                case "stop":
                    var scene = Open(request.target);
                    var instance = Find(scene, request.label);
                    Require(IsEffect(instance.gameObject), "Handle does not reference an effect instance");
                    Object.DestroyImmediate(instance.gameObject);
                    Save(scene, request.target);
                    receipt.stopped = true;
                    receipt.scope = "editor_scene";
                    break;
                default: throw new NotSupportedException(request.operation);
            }
            receipt.ok = true;
        }
        catch (Exception error)
        {
            var cause = error.InnerException ?? error;
            receipt.error = cause.Message;
            receipt.not_verified = cause is NotSupportedException;
        }
        Console.WriteLine("A3GAME_RESULT " + JsonUtility.ToJson(receipt));
        if (!receipt.ok) EditorApplication.Exit(1);
    }
}
