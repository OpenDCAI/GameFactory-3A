import * as THREE from './vendor/three.module.js';
import { createScene } from './scene.js';

const profile = await fetch('./profile.json').then(r => r.json());
const { scene, camera, update, configureRenderer, prepareRender } = await createScene();
const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(1);
renderer.setSize(profile.width, profile.height);
if (configureRenderer) configureRenderer(renderer);
document.body.appendChild(renderer.domElement);
if (prepareRender) await prepareRender(renderer);
window.renderAt = t => {
  update(t);
  scene.updateMatrixWorld(true);
  camera.updateMatrixWorld(true);
  renderer.render(scene, camera);
  let meshes = 0, finite = true;
  scene.traverse(o => {
    if (o.isMesh) meshes++;
    if (!o.matrixWorld.elements.every(Number.isFinite)) finite = false;
  });
  finite = finite && camera.matrixWorld.elements.every(Number.isFinite)
    && camera.projectionMatrix.elements.every(Number.isFinite);
  return { meshes, transforms_finite: finite };
};
window.renderAt(0);
window.sceneReady = true;
if (!new URLSearchParams(location.search).has('capture')) {
  const start = performance.now();
  renderer.setAnimationLoop(() => window.renderAt(((performance.now() - start) / 1000) % profile.duration_sec));
}
