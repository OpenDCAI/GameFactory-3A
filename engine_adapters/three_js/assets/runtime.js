import { AnimationMixer, MeshStandardMaterial, Points, PointsMaterial, PropertyBinding, SRGBColorSpace, TextureLoader } from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { FBXLoader } from 'three/addons/loaders/FBXLoader.js';
import { OBJLoader } from 'three/addons/loaders/OBJLoader.js';
import { MTLLoader } from 'three/addons/loaders/MTLLoader.js';
import { PLYLoader } from 'three/addons/loaders/PLYLoader.js';

export async function loadModel(url, { materialLibrary } = {}) {
  switch (new URL(url, location.href).pathname.split('.').pop().toLowerCase()) {
    case 'gltf': case 'glb': {
      const gltf = await new GLTFLoader().loadAsync(url);
      return { object: gltf.scene, clips: gltf.animations };
    }
    case 'fbx': {
      const object = await new FBXLoader().loadAsync(url);
      return { object, clips: object.animations };
    }
    case 'obj': {
      const loader = new OBJLoader();
      if (materialLibrary) loader.setMaterials(await new MTLLoader().loadAsync(materialLibrary));
      return { object: await loader.loadAsync(url), clips: [] };
    }
    default: throw new Error(`Unsupported Three.js model URL: ${url}`);
  }
}

export async function loadPointCloud(url, { size = 0.03, color = 0xffffff } = {}) {
  const geometry = await new PLYLoader().loadAsync(url);
  if (!geometry.getAttribute('position')?.count) throw new Error(`No points in ${url}`);
  return new Points(geometry, new PointsMaterial({ size, color, vertexColors: geometry.hasAttribute('color') }));
}

const maps = new Set(['map', 'normalMap', 'roughnessMap', 'metalnessMap', 'aoMap', 'emissiveMap']);

export async function loadBindings(targets, url = '/assets/bindings.json') {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Binding manifest ${url}: HTTP ${response.status}`);
  const { bindings } = await response.json();
  const results = [];
  for (const { target, resource, kind, options, ...legacyOptions } of bindings) {
    const settings = options ?? legacyOptions;
    if (!Object.hasOwn(targets, target)) throw new Error(`Unknown binding target: ${target}`);
    const object = targets[target];
    switch (kind) {
      case 'pbr_material': {
        if (!object?.isMesh) throw new Error(`PBR target ${target} must be a mesh`);
        const material = object.material?.isMeshStandardMaterial
          ? object.material.clone() : new MeshStandardMaterial();
        const textures = await Promise.all(Object.entries({ map: resource, ...settings.maps }).map(async ([slot, path]) => {
          if (!maps.has(slot)) throw new Error(`Unsupported PBR texture slot: ${slot}`);
          const texture = await new TextureLoader().loadAsync(path);
          if (slot === 'map' || slot === 'emissiveMap') texture.colorSpace = SRGBColorSpace;
          if (settings.flipY !== undefined) texture.flipY = settings.flipY;
          return [slot, texture];
        }));
        Object.assign(material, Object.fromEntries(textures));
        object.material = material;
        results.push({ target, resource, kind, material });
        break;
      }
      case 'motion': {
        if (!object?.isObject3D) throw new Error(`Motion target ${target} must be an Object3D`);
        const { clips } = await loadModel(resource);
        const clip = settings.clip ? clips.find(item => item.name === settings.clip) : clips[0];
        if (!clip) throw new Error(`No requested animation clip in ${resource}`);
        // Test track names against the actual loaded target before creating the action.
        for (const track of clip.tracks) {
          const parsed = PropertyBinding.parseTrackName(track.name);
          if (!PropertyBinding.findNode(object, parsed.nodeName))
            throw new Error(`Missing motion target ${track.name} in ${target}`);
        }
        const mixer = new AnimationMixer(object);
        results.push({ target, resource, kind, clip, mixer, action: mixer.clipAction(clip) });
        break;
      }
      case 'audio': case 'cg_video': {
        const tag = kind === 'audio' ? 'audio' : 'video';
        if (object?.localName !== tag) throw new Error(`${target} must be a ${tag} element`);
        object.src = resource;
        results.push({ target, resource, kind, element: object });
        break;
      }
      default: throw new Error(`Unsupported binding kind: ${kind}`);
    }
  }
  return results;
}
