import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';

type SceneStatus = 'loading' | 'ready' | 'unavailable';

function makeStudioEnvironment(): THREE.CanvasTexture {
  const canvas = document.createElement('canvas');
  canvas.width = 1024;
  canvas.height = 512;
  const context = canvas.getContext('2d');
  if (!context) throw new Error('Canvas 2D is unavailable.');

  const backdrop = context.createLinearGradient(0, 0, 0, canvas.height);
  backdrop.addColorStop(0, '#fff9ff');
  backdrop.addColorStop(0.48, '#e8d9f6');
  backdrop.addColorStop(1, '#4b365f');
  context.fillStyle = backdrop;
  context.fillRect(0, 0, canvas.width, canvas.height);

  // Long, soft studio panels create broad glossy highlights on the resin tubes.
  for (const [x, width, tint] of [
    [24, 230, '#fffefd'], [218, 224, '#ffe0df'], [410, 250, '#ffffff'],
    [626, 220, '#e7c9ff'], [814, 190, '#fff8f0'],
  ] as const) {
    const panel = context.createLinearGradient(x, 0, x + width, 0);
    panel.addColorStop(0, 'rgba(255,255,255,0)');
    panel.addColorStop(0.36, `${tint}cc`);
    panel.addColorStop(0.74, `${tint}ee`);
    panel.addColorStop(1, 'rgba(255,255,255,0)');
    context.fillStyle = panel;
    context.fillRect(x, 32, width, 448);
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.mapping = THREE.EquirectangularReflectionMapping;
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

export default function KnotSculpture() {
  const mountRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<SceneStatus>('loading');

  useEffect(() => {
    const host = mountRef.current;
    if (!host) return;

    let renderer: THREE.WebGLRenderer | null = null;
    let frameId = 0;
    let observer: ResizeObserver | null = null;
    let visibilityObserver: IntersectionObserver | null = null;
    let failureFrame = 0;
    let pointerX = 0;
    let pointerY = 0;
    let isInView = false;
    let disposed = false;
    const geometries: THREE.BufferGeometry[] = [];
    const materials: THREE.Material[] = [];
    const textures: THREE.Texture[] = [];
    const motionPreference = window.matchMedia('(prefers-reduced-motion: reduce)');

    try {
      const scene = new THREE.Scene();
      const camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100);
      const baseCameraPosition = new THREE.Vector3(2.35, 2.05, 7.35);
      const baseCameraDistance = baseCameraPosition.length();
      camera.position.copy(baseCameraPosition);
      camera.lookAt(0, 0, 0);

      renderer = new THREE.WebGLRenderer({
        alpha: true,
        antialias: true,
        powerPreference: 'high-performance',
      });
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.8));
      renderer.setClearColor(0x000000, 0);
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.NeutralToneMapping;
      renderer.toneMappingExposure = 0.96;
      host.appendChild(renderer.domElement);

      const studioEnvironment = makeStudioEnvironment();
      textures.push(studioEnvironment);
      scene.environment = studioEnvironment;
      scene.environmentIntensity = 0.72;

      const sculpture = new THREE.Group();
      sculpture.rotation.set(-0.05, 0.17, -0.08);
      sculpture.scale.setScalar(1.0);
      scene.add(sculpture);

      const coralMaterial = new THREE.MeshPhysicalMaterial({
        color: 0xef3b34,
        roughness: 0.19,
        metalness: 0.02,
        clearcoat: 1,
        clearcoatRoughness: 0.075,
      });
      const lavenderMaterial = new THREE.MeshPhysicalMaterial({
        color: 0xb979e6,
        roughness: 0.18,
        metalness: 0.025,
        clearcoat: 1,
        clearcoatRoughness: 0.07,
      });
      materials.push(coralMaterial, lavenderMaterial);

      const closedPath = (points: [number, number, number][]) =>
        new THREE.CatmullRomCurve3(
          points.map(([x, y, z]) => new THREE.Vector3(x, y, z)),
          true,
          'centripetal',
        );

      // Hand-shaped path: it rises into the high arch, folds behind the purple
      // loop, then returns as the diagonal coral strand across the foreground.
      const coralArchCurve = closedPath([
        [-1.62, -0.18, -0.46], [-1.72, 0.55, -0.52], [-1.58, 1.34, -0.55],
        [-1.2, 1.92, -0.52], [-0.62, 2.18, -0.48], [0.05, 2.02, -0.32],
        [0.62, 1.52, -0.05], [0.92, 0.84, 0.4], [0.84, 0.22, 0.95],
        [0.46, -0.08, 1.22], [-0.05, 0.02, 1.42], [-0.55, 0.22, 1.48],
        [-0.92, -0.1, 1.5], [-0.66, -0.62, 1.48], [-0.05, -1.08, 1.34],
        [0.72, -1.48, 1.06], [1.35, -1.44, 0.56], [1.7, -0.84, -0.16],
        [1.58, -0.08, -0.56], [0.98, 0.34, -0.8], [0.18, 0.18, -0.92],
        [-0.62, -0.32, -0.82], [-1.32, -0.72, -0.46],
      ]);

      // This smaller return sits behind the main crossing and appears through
      // the right and lower openings, as in the reference knot.
      const coralRearCurve = closedPath([
        [0.04, 1.02, -0.98], [0.66, 1.34, -0.8], [1.32, 1.15, -0.48],
        [1.82, 0.58, -0.08], [1.98, -0.2, 0.06], [1.68, -0.92, -0.22],
        [1.04, -1.48, -0.62], [0.34, -1.55, -0.88], [-0.06, -0.96, -0.96],
        [-0.14, -0.14, -1.02],
      ]);

      // Broad, asymmetrical front loop with a clear central opening.
      const lavenderCurve = closedPath([
        [-1.64, -0.3, 0.66], [-1.58, 0.44, 0.68], [-1.2, 1.06, 0.5],
        [-0.56, 1.44, 0.08], [0.24, 1.48, -0.28], [0.94, 1.12, -0.34],
        [1.38, 0.5, -0.14], [1.5, -0.26, 0.12], [1.12, -0.98, 0.48],
        [0.46, -1.4, 0.74], [-0.34, -1.48, 0.82], [-1.02, -1.1, 0.78],
        [-1.48, -0.64, 0.7],
      ]);

      const coralArchGeometry = new THREE.TubeGeometry(coralArchCurve, 520, 0.32, 48, true);
      const coralRearGeometry = new THREE.TubeGeometry(coralRearCurve, 320, 0.3, 48, true);
      const lavenderGeometry = new THREE.TubeGeometry(lavenderCurve, 480, 0.36, 48, true);
      geometries.push(coralArchGeometry, coralRearGeometry, lavenderGeometry);
      const coralArch = new THREE.Mesh(coralArchGeometry, coralMaterial);
      const coralRear = new THREE.Mesh(coralRearGeometry, coralMaterial);
      const lavenderLoop = new THREE.Mesh(lavenderGeometry, lavenderMaterial);
      for (const mesh of [coralArch, coralRear, lavenderLoop]) {
        mesh.frustumCulled = true;
      }
      sculpture.add(coralArch, coralRear, lavenderLoop);

      const orbitGeometry = new THREE.TorusGeometry(2.1, 0.009, 10, 280);
      const orbitMaterial = new THREE.MeshBasicMaterial({
        color: 0xe0ff22,
        transparent: true,
        opacity: 0.94,
        toneMapped: false,
      });
      geometries.push(orbitGeometry);
      materials.push(orbitMaterial);
      const orbit = new THREE.Mesh(orbitGeometry, orbitMaterial);
      orbit.scale.set(1.15, 0.58, 1);
      orbit.rotation.set(0.68, -0.18, 0.08);
      scene.add(orbit);

      const orbGeometry = new THREE.SphereGeometry(1, 96, 64);
      const violetOrbMaterial = new THREE.MeshPhysicalMaterial({
        color: 0xa659ef,
        roughness: 0.13,
        metalness: 0.03,
        clearcoat: 1,
      });
      const limeOrbMaterial = new THREE.MeshPhysicalMaterial({
        color: 0xd4f03a,
        roughness: 0.13,
        metalness: 0.02,
        clearcoat: 1,
      });
      geometries.push(orbGeometry);
      materials.push(violetOrbMaterial, limeOrbMaterial);

      const violetOrb = new THREE.Mesh(orbGeometry, violetOrbMaterial);
      violetOrb.position.set(1.62, 1.65, 0.95);
      violetOrb.scale.setScalar(0.2);
      const limeOrb = new THREE.Mesh(orbGeometry, limeOrbMaterial);
      limeOrb.position.set(1.48, -0.48, 1.5);
      limeOrb.scale.setScalar(0.43);
      scene.add(violetOrb, limeOrb);

      scene.add(new THREE.HemisphereLight(0xfff8ff, 0x715280, 0.4));
      scene.add(new THREE.AmbientLight(0xffffff, 0.08));

      const keyLight = new THREE.DirectionalLight(0xfff6f2, 3.5);
      keyLight.position.set(-3.8, 4.8, 5.5);
      scene.add(keyLight);
      const lavenderLight = new THREE.DirectionalLight(0xe2c3ff, 2.1);
      lavenderLight.position.set(4.5, 2.5, 3.2);
      scene.add(lavenderLight);
      const rimLight = new THREE.DirectionalLight(0xff6b79, 0.2);
      rimLight.position.set(-1.5, -3.3, -4.2);
      scene.add(rimLight);
      const highlightLight = new THREE.PointLight(0xffffff, 34, 13, 2);
      highlightLight.position.set(-1.8, 3.5, 4.8);
      scene.add(highlightLight);

      const resize = () => {
        if (!renderer || disposed) return;
        const bounds = host.getBoundingClientRect();
        const width = Math.max(1, Math.round(bounds.width));
        const height = Math.max(1, Math.round(bounds.height));
        camera.aspect = width / height;
        const fitDistance = Math.max(baseCameraDistance, 7.94 / Math.max(camera.aspect, 0.6));
        camera.position.copy(baseCameraPosition).multiplyScalar(fitDistance / baseCameraDistance);
        camera.lookAt(0, 0, 0);
        camera.updateProjectionMatrix();
        renderer.setSize(width, height, false);
        if (motionPreference.matches || !isInView) renderer.render(scene, camera);
      };

      const renderFrame = () => {
        if (!renderer || disposed || !isInView) return;
        if (!motionPreference.matches) {
          sculpture.rotation.x += (-0.05 - pointerY * 0.065 - sculpture.rotation.x) * 0.045;
          sculpture.rotation.y += (0.17 + pointerX * 0.1 - sculpture.rotation.y) * 0.045;
          sculpture.rotation.z += (-0.08 + pointerX * 0.035 - sculpture.rotation.z) * 0.045;
          orbit.rotation.z += (0.08 + pointerX * 0.025 - orbit.rotation.z) * 0.04;
        }
        renderer.render(scene, camera);
        setStatus('ready');
        if (!motionPreference.matches && isInView) frameId = window.requestAnimationFrame(renderFrame);
      };

      const startFrames = () => {
        window.cancelAnimationFrame(frameId);
        if (motionPreference.matches || !isInView) {
          resize();
          renderer?.render(scene, camera);
          setStatus('ready');
        } else {
          frameId = window.requestAnimationFrame(renderFrame);
        }
      };

      const handlePointerMove = (event: PointerEvent) => {
        if (motionPreference.matches) return;
        const bounds = host.getBoundingClientRect();
        pointerX = ((event.clientX - bounds.left) / bounds.width) * 2 - 1;
        pointerY = ((event.clientY - bounds.top) / bounds.height) * 2 - 1;
      };

      const handlePointerLeave = () => {
        pointerX = 0;
        pointerY = 0;
      };

      observer = new ResizeObserver(resize);
      observer.observe(host);
      visibilityObserver = new IntersectionObserver(([entry]) => {
        isInView = entry.isIntersecting;
        startFrames();
      });
      visibilityObserver.observe(host);
      host.addEventListener('pointermove', handlePointerMove, { passive: true });
      host.addEventListener('pointerleave', handlePointerLeave, { passive: true });
      motionPreference.addEventListener('change', startFrames);
      resize();
      startFrames();

      return () => {
        disposed = true;
        window.cancelAnimationFrame(frameId);
        observer?.disconnect();
        visibilityObserver?.disconnect();
        host.removeEventListener('pointermove', handlePointerMove);
        host.removeEventListener('pointerleave', handlePointerLeave);
        motionPreference.removeEventListener('change', startFrames);
        geometries.forEach((geometry) => geometry.dispose());
        materials.forEach((material) => material.dispose());
        textures.forEach((texture) => texture.dispose());
        renderer?.domElement.remove();
        renderer?.dispose();
      };
    } catch {
      geometries.forEach((geometry) => geometry.dispose());
      materials.forEach((material) => material.dispose());
      textures.forEach((texture) => texture.dispose());
      renderer?.domElement.remove();
      renderer?.dispose();
      failureFrame = window.requestAnimationFrame(() => setStatus('unavailable'));
      return () => {
        disposed = true;
        window.cancelAnimationFrame(failureFrame);
        observer?.disconnect();
        visibilityObserver?.disconnect();
        renderer?.domElement.remove();
        renderer?.dispose();
      };
    }
  }, []);

  return (
    <div className="knot-sculpture" role="img" aria-label="Glossy coral and lavender interlocking 3D loops">
      <div className="knot-canvas-host" ref={mountRef} />
      <span className="scene-status" aria-live="polite" hidden={status === 'ready'}>
        {status === 'loading' ? 'Preparing 3D scene' : '3D preview unavailable'}
      </span>
    </div>
  );
}
