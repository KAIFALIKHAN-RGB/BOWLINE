import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';

type SceneStatus = 'loading' | 'ready' | 'unavailable';

// Keep the high-contrast reflection cards local to the two hero finishes.
function makeResinReflections(): THREE.CanvasTexture {
  const canvas = document.createElement('canvas');
  canvas.width = 1024;
  canvas.height = 512;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('Canvas 2D is unavailable.');

  const backdrop = ctx.createLinearGradient(0, 0, 0, canvas.height);
  backdrop.addColorStop(0, '#554466');
  backdrop.addColorStop(0.48, '#1e102b');
  backdrop.addColorStop(1, '#442034');
  ctx.fillStyle = backdrop;
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  // Paired softboxes produce long highlights that follow the curved surface.
  const card = (x: number, y: number, width: number, height: number, tint: string) => {
    const strip = ctx.createLinearGradient(x, 0, x + width, 0);
    strip.addColorStop(0, tint + '00');
    strip.addColorStop(0.15, tint);
    strip.addColorStop(0.7, tint);
    strip.addColorStop(1, tint + '00');
    ctx.fillStyle = strip;
    ctx.fillRect(x, y, width, height);
  };
  card(68, 110, 86, 154, '#f5d6ff');
  card(330, 135, 50, 115, '#fff5ff');
  card(548, 96, 74, 125, '#fff3ed');
  card(638, 108, 18, 115, '#ffffff');
  card(845, 112, 65, 173, '#ffffff');
  card(922, 122, 14, 145, '#ffe1df');
  card(725, 345, 150, 46, '#bd737e');
  return reflectionTexture(canvas);
}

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
  return reflectionTexture(canvas);
}

function reflectionTexture(canvas: HTMLCanvasElement) {
  const texture = new THREE.CanvasTexture(canvas);
  texture.mapping = THREE.EquirectangularReflectionMapping;
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

const compactViewport = '(max-width: 767px)';

export default function KnotSculpture({ hero = false }: { hero?: boolean }) {
  const mountRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<SceneStatus>('loading');

  const [compact, setCompact] = useState(() => hero && window.matchMedia(compactViewport).matches);

  useEffect(() => {
    if (!hero) return;
    const viewport = window.matchMedia(compactViewport);
    const sync = () => setCompact(viewport.matches);
    sync();
    viewport.addEventListener('change', sync);
    return () => viewport.removeEventListener('change', sync);
  }, [hero]);

  useEffect(() => {
    const mobileHero = hero && compact;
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
    let keyShadow: THREE.DirectionalLightShadow | undefined;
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
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, mobileHero ? 1.5 : 1.8));
      renderer.setClearColor(0x000000, 0);
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.NeutralToneMapping;
      renderer.toneMappingExposure = 0.96;
      host.appendChild(renderer.domElement);

      const studioEnvironment = makeStudioEnvironment();
      textures.push(studioEnvironment);
      scene.environment = studioEnvironment;
      scene.environmentIntensity = hero ? 0.38 : 0.72;

      const sculpture = new THREE.Group();
      sculpture.rotation.set(-0.05, 0.17, -0.08);
      sculpture.scale.setScalar(hero ? 1.04 : 1.0);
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
      if (hero) {
        const reflections = makeResinReflections();
        textures.push(reflections);
        coralMaterial.color.setHex(0xf44330);
        lavenderMaterial.color.setHex(0xb77be5);
        for (const finish of [coralMaterial, lavenderMaterial]) {
          finish.envMap = reflections;
          finish.envMapIntensity = 4.8;
          finish.roughness = 0.24;
          finish.clearcoatRoughness = 0.145;
          finish.ior = 1.55;
        }
      }

      const closedPath = (points: [number, number, number][]) =>
        new THREE.CatmullRomCurve3(
          points.map(([x, y, z]) => new THREE.Vector3(x, y, z)),
          true,
          'centripetal',
        );

      // Tall arch over the lavender crown, returning behind the lower loop.
      const coralArchCurve = closedPath(hero ? [
        [-1.564, 0.981, -0.325], [-1.668, 1.271, -0.154], [-1.642, 1.501, 0.022],
        [-1.505, 1.655, 0.197], [-1.284, 1.727, 0.363], [-1.013, 1.71, 0.509],
        [-0.728, 1.609, 0.621], [-0.463, 1.431, 0.68], [-0.252, 1.185, 0.665],
        [-0.113, 0.888, 0.564], [-0.024, 0.559, 0.405], [0.051, 0.218, 0.222],
        [0.164, -0.12, 0.058], [0.355, -0.443, -0.058], [0.609, -0.752, -0.131],
        [0.888, -1.047, -0.177], [1.117, -1.331, -0.207], [1.228, -1.6, -0.235],
        [1.214, -1.842, -0.267], [1.086, -2.038, -0.308], [0.868, -2.147, -0.36],
        [0.591, -2.133, -0.422], [0.293, -1.996, -0.492], [0.012, -1.749, -0.563],
        [-0.232, -1.417, -0.626], [-0.43, -1.024, -0.669], [-0.613, -0.597, -0.686],
        [-0.817, -0.157, -0.669], [-1.059, 0.265, -0.605], [-1.334, 0.646, -0.483],
      ] : [
        [-1.62, -0.18, -0.46], [-1.72, 0.55, -0.52], [-1.58, 1.34, -0.55],
        [-1.2, 1.92, -0.52], [-0.62, 2.18, -0.48], [0.05, 2.02, -0.32],
        [0.62, 1.52, -0.05], [0.92, 0.84, 0.4], [0.84, 0.22, 0.95],
        [0.46, -0.08, 1.22], [-0.05, 0.02, 1.42], [-0.55, 0.22, 1.48],
        [-0.92, -0.1, 1.5], [-0.66, -0.62, 1.48], [-0.05, -1.08, 1.34],
        [0.72, -1.48, 1.06], [1.35, -1.44, 0.56], [1.7, -0.84, -0.16],
        [1.58, -0.08, -0.56], [0.98, 0.34, -0.8], [0.18, 0.18, -0.92],
        [-0.62, -0.32, -0.82], [-1.32, -0.72, -0.46],
      ]);

      // Diagonal foreground strand with its far return tucked behind the arch.
      const coralRearCurve = closedPath(hero ? [
        [-1.223, -0.101, 0.111], [-0.893, 0.027, 0.45], [-0.522, 0.12, 0.764],
        [-0.16, 0.158, 1.049], [0.184, 0.127, 1.276], [0.509, 0.03, 1.411],
        [0.81, -0.086, 1.439], [1.079, -0.169, 1.352], [1.306, -0.19, 1.165],
        [1.482, -0.133, 0.898], [1.586, -0.021, 0.575], [1.602, 0.114, 0.223],
        [1.523, 0.237, -0.136], [1.349, 0.315, -0.478], [1.091, 0.327, -0.79],
        [0.766, 0.263, -1.059], [0.392, 0.133, -1.273], [-0.01, -0.04, -1.416],
        [-0.422, -0.212, -1.471], [-0.821, -0.339, -1.422], [-1.17, -0.406, -1.256],
        [-1.423, -0.41, -0.975], [-1.53, -0.352, -0.623], [-1.452, -0.239, -0.252],
      ] : [
        [0.04, 1.02, -0.98], [0.66, 1.34, -0.8], [1.32, 1.15, -0.48],
        [1.82, 0.58, -0.08], [1.98, -0.2, 0.06], [1.68, -0.92, -0.22],
        [1.04, -1.48, -0.62], [0.34, -1.55, -0.88], [-0.06, -0.96, -0.96],
        [-0.14, -0.14, -1.02],
      ]);

      // Left edge wraps over the diagonal before dipping below the crown.
      const lavenderCurve = closedPath(hero ? [
        [-1.115, 0.18, 1.317], [-1.154, 0.448, 1.125], [-1.116, 0.668, 0.854],
        [-1.003, 0.818, 0.524], [-0.818, 0.922, 0.193], [-0.572, 1.006, -0.078],
        [-0.29, 1.064, -0.268], [-0.002, 1.084, -0.37], [0.27, 1.05, -0.382],
        [0.504, 0.952, -0.31], [0.686, 0.791, -0.167], [0.806, 0.577, 0.027],
        [0.853, 0.323, 0.243], [0.818, 0.048, 0.453], [0.694, -0.219, 0.646],
        [0.484, -0.448, 0.82], [0.221, -0.61, 0.985], [-0.061, -0.683, 1.147],
        [-0.342, -0.663, 1.292], [-0.604, -0.552, 1.399], [-0.83, -0.36, 1.448],
        [-1.004, -0.103, 1.423],
      ] : [
        [-1.64, -0.3, 0.66], [-1.58, 0.44, 0.68], [-1.2, 1.06, 0.5],
        [-0.56, 1.44, 0.08], [0.24, 1.48, -0.28], [0.94, 1.12, -0.34],
        [1.38, 0.5, -0.14], [1.5, -0.26, 0.12], [1.12, -0.98, 0.48],
        [0.46, -1.4, 0.74], [-0.34, -1.48, 0.82], [-1.02, -1.1, 0.78],
        [-1.48, -0.64, 0.7],
      ]);

      // Fewer subdivisions on small canvases, with identical paths and radii.
      const sides = mobileHero ? 28 : 48;
      const coralArchGeometry = new THREE.TubeGeometry(coralArchCurve, mobileHero ? 208 : 520, hero ? 0.35 : 0.32, sides, true);
      const coralRearGeometry = new THREE.TubeGeometry(coralRearCurve, mobileHero ? 144 : 320, hero ? 0.33 : 0.3, sides, true);
      const lavenderGeometry = new THREE.TubeGeometry(lavenderCurve, mobileHero ? 192 : 480, hero ? 0.40 : 0.36, sides, true);
      geometries.push(coralArchGeometry, coralRearGeometry, lavenderGeometry);
      const coralArch = new THREE.Mesh(coralArchGeometry, coralMaterial);
      const coralRear = new THREE.Mesh(coralRearGeometry, coralMaterial);
      const lavenderLoop = new THREE.Mesh(lavenderGeometry, lavenderMaterial);
      for (const mesh of [coralArch, coralRear, lavenderLoop]) {
        mesh.frustumCulled = true;
        mesh.castShadow = hero;
        mesh.receiveShadow = hero;
      }
      sculpture.add(coralArch, coralRear, lavenderLoop);

      const orbitGeometry = new THREE.TorusGeometry(2.1, hero ? 0.011 : 0.009, 10, mobileHero ? 160 : 280);
      const orbitMaterial = new THREE.MeshBasicMaterial({
        color: 0xe0ff22,
        transparent: true,
        opacity: 0.94,
        toneMapped: false,
      });
      geometries.push(orbitGeometry);
      materials.push(orbitMaterial);
      const orbit = new THREE.Mesh(orbitGeometry, orbitMaterial);
      if (hero) {
        // Tilt in camera space so the lower arc passes in front of the weave.
        const orbitPlane = new THREE.Group();
        orbitPlane.quaternion.copy(camera.quaternion);
        orbitPlane.translateY(0.5);
        orbitPlane.rotateZ(-0.14);
        orbitPlane.rotateX(-1.26);
        orbit.scale.set(1.035, 1.14, 1);
        orbit.rotation.z = 0.08;
        orbitPlane.add(orbit);
        scene.add(orbitPlane);
      } else {
        orbit.scale.set(1.15, 0.58, 1);
        orbit.rotation.set(0.68, -0.18, 0.08);
        scene.add(orbit);
      }

      const orbGeometry = new THREE.SphereGeometry(1, mobileHero ? 48 : 96, mobileHero ? 32 : 64);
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
      const limeOrb = new THREE.Mesh(orbGeometry, limeOrbMaterial);
      if (hero) {
        // Camera-relative offsets keep the violet accent behind the weave
        // and place the lime highlight on the lower foreground strand.
        violetOrb.position.set(1.58, 1.49, -0.8).applyQuaternion(camera.quaternion);
        violetOrb.scale.setScalar(0.23);
        limeOrb.position.set(0.93, -0.78, 2.42).applyQuaternion(camera.quaternion);
        limeOrb.scale.setScalar(0.3);

        // Reuse the existing studio cards, softening the distant reflection.
        violetOrbMaterial.envMap = lavenderMaterial.envMap;
        violetOrbMaterial.envMapIntensity = 3.2;
        violetOrbMaterial.color.setHex(0xb469ef);
        violetOrbMaterial.roughness = 0.42;
        violetOrbMaterial.clearcoatRoughness = 0.32;
        limeOrbMaterial.envMap = coralMaterial.envMap;
        limeOrbMaterial.envMapIntensity = 5.2;
        limeOrbMaterial.color.setHex(0xddff18);
        limeOrbMaterial.roughness = 0.2;
        limeOrbMaterial.clearcoatRoughness = 0.1;
      } else {
        violetOrb.position.set(1.62, 1.65, 0.95);
        violetOrb.scale.setScalar(0.2);
        limeOrb.position.set(1.48, -0.48, 1.5);
        limeOrb.scale.setScalar(0.43);
      }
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

      if (hero) {
        // One soft key casts across the weave. Keep the fill and rim unshadowed.
        renderer.shadowMap.enabled = true;
        renderer.shadowMap.type = THREE.VSMShadowMap;
        keyLight.position.set(-3.1, 5.8, 5.4);
        keyLight.intensity = 4.2;
        keyLight.castShadow = true;
        keyShadow = keyLight.shadow;
        const shadowSize = mobileHero ? 512 : 1024;
        keyShadow.mapSize.set(shadowSize, shadowSize);
        Object.assign(keyShadow.camera, {
          left: -2.8, right: 2.8, top: 2.8, bottom: -2.8, near: 4, far: 13,
        });
        keyShadow.camera.updateProjectionMatrix();
        keyShadow.normalBias = 0.016;
        keyShadow.bias = -0.00035;
        keyShadow.radius = mobileHero ? 11 : 22;
        keyShadow.blurSamples = mobileHero ? 8 : 16;
        const bounce = new THREE.DirectionalLight(0xffd6e8, 1.15);
        bounce.position.set(-2, -4, 1);
        scene.add(bounce);
        lavenderLight.position.set(5, 2, -1);
        lavenderLight.intensity = 1.65;
        rimLight.position.set(1.2, 3, -5);
        rimLight.color.setHex(0xffd4dc);
        rimLight.intensity = 3;
        highlightLight.intensity = 17;
      }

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

      // Advance only while visible. Use elapsed seconds for consistent damping.
      let lastTime: number | undefined;
      let elapsed = 0;
      const restViolet = violetOrb.position.clone();
      const restLime = limeOrb.position.clone();
      const up = new THREE.Vector3(0, 1, 0).applyQuaternion(camera.quaternion);
      const poseHero = (time: number, blend: number) => {
        const wave = Math.sin(time * Math.PI / 4);
        const sway = Math.sin(time * Math.PI / 6);
        sculpture.position.copy(up).multiplyScalar(wave * 0.046);
        sculpture.rotation.x += (-0.05 - pointerY * 0.065 + wave * 0.018 - sculpture.rotation.x) * blend;
        sculpture.rotation.y += (0.17 + pointerX * 0.1 + sway * 0.035 - sculpture.rotation.y) * blend;
        sculpture.rotation.z += (-0.08 + pointerX * 0.035 - wave * 0.012 - sculpture.rotation.z) * blend;
        orbit.rotation.z += (0.08 + pointerX * 0.025 + sway * 0.13 - orbit.rotation.z) * blend;
        violetOrb.position.copy(restViolet).addScaledVector(up, Math.sin(time * 1.1) * 0.068);
        limeOrb.position.copy(restLime).addScaledVector(up, wave * 0.025);
      };

      const renderFrame = (now: number) => {
        if (!renderer || disposed || !isInView) return;
        if (hero && !motionPreference.matches) {
          const dt = lastTime === undefined ? 0 : Math.min((now - lastTime) / 1000, 0.1);
          lastTime = now;
          elapsed += dt;
          poseHero(elapsed, 1 - Math.exp(-4.5 * dt));
        } else if (!motionPreference.matches) {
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
        lastTime = undefined;
        if (hero && motionPreference.matches) {
          pointerX = pointerY = elapsed = 0;
          poseHero(0, 1);
        }
        if (hero && !isInView) return;
        if (motionPreference.matches || !isInView) {
          resize();
          renderer?.render(scene, camera);
          setStatus('ready');
        } else {
          frameId = window.requestAnimationFrame(renderFrame);
        }
      };

      const handlePointerMove = (event: PointerEvent) => {
        if (motionPreference.matches || (hero && event.pointerType === 'touch')) return;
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
        keyShadow?.dispose();
        textures.forEach((texture) => texture.dispose());
        renderer?.domElement.remove();
        renderer?.dispose();
      };
    } catch {
      geometries.forEach((geometry) => geometry.dispose());
      materials.forEach((material) => material.dispose());
      keyShadow?.dispose();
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
  }, [hero, compact]);

  return (
    <div className="knot-sculpture" role="img" aria-label="Glossy coral and lavender interlocking 3D loops">
      <div className="knot-canvas-host" ref={mountRef} />
      <span className="scene-status" aria-live="polite" hidden={status === 'ready'}>
        {status === 'loading' ? 'Preparing 3D scene' : '3D preview unavailable'}
      </span>
    </div>
  );
}
