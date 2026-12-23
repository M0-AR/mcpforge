import * as THREE from "three";

const TAU = Math.PI * 2;
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

function roundedRectPath(ctx, x, y, width, height, radius) {
  const r = Math.min(radius, width / 2, height / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + width - r, y);
  ctx.quadraticCurveTo(x + width, y, x + width, y + r);
  ctx.lineTo(x + width, y + height - r);
  ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height);
  ctx.lineTo(x + r, y + height);
  ctx.quadraticCurveTo(x, y + height, x, y + height - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}

function createRenderer(canvas) {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      powerPreference: "high-performance",
    });
  } catch (error) {
    throw new Error("WebGL is unavailable in this browser.");
  }
  if (!renderer.getContext()) {
    throw new Error("WebGL is unavailable in this browser.");
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.12;
  return renderer;
}

function createLabelSprite(text, options = {}) {
  const {
    width = 512,
    height = 160,
    fontSize = 48,
    scale = 0.6,
    fg = "#eafff8",
    bg = "rgba(5, 25, 22, 0.86)",
    border = "rgba(200, 241, 105, 0.42)",
    circle = false,
    fontWeight = 700,
    fontFamily = '"Avenir Next", "Segoe UI", sans-serif',
  } = options;
  const labelCanvas = document.createElement("canvas");
  labelCanvas.width = width;
  labelCanvas.height = height;
  const ctx = labelCanvas.getContext("2d");
  if (!ctx) return null;

  const pad = circle ? 10 : 12;
  if (circle) {
    ctx.beginPath();
    ctx.arc(width / 2, height / 2, Math.min(width, height) / 2 - pad, 0, TAU);
    ctx.fillStyle = bg;
    ctx.fill();
    ctx.lineWidth = 7;
    ctx.strokeStyle = border;
    ctx.stroke();
  } else {
    roundedRectPath(ctx, pad, pad, width - pad * 2, height - pad * 2, 34);
    ctx.fillStyle = bg;
    ctx.fill();
    ctx.lineWidth = 4;
    ctx.strokeStyle = border;
    ctx.stroke();
  }

  ctx.font = `${fontWeight} ${fontSize}px ${fontFamily}`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = fg;
  ctx.fillText(text, width / 2, height / 2 + fontSize * 0.04);

  const texture = new THREE.CanvasTexture(labelCanvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.minFilter = THREE.LinearFilter;
  texture.generateMipmaps = false;

  const material = new THREE.SpriteMaterial({
    map: texture,
    transparent: true,
    depthTest: false,
    depthWrite: false,
  });
  const sprite = new THREE.Sprite(material);
  sprite.scale.set(scale * (width / height), scale, 1);
  sprite.renderOrder = 20;
  return sprite;
}

function disposeObject(root) {
  root.traverse((object) => {
    if (object.geometry) object.geometry.dispose();
    if (object.material) {
      const materials = Array.isArray(object.material) ? object.material : [object.material];
      for (const material of materials) {
        for (const value of Object.values(material)) {
          if (value && value.isTexture) value.dispose();
        }
        if (material.map && material.map.isTexture) material.map.dispose();
        material.dispose();
      }
    }
  });
}

function observeCanvas(host, canvas, callback) {
  let observer = null;
  const handleResize = () => {
    const rect = host.getBoundingClientRect();
    const width = Math.max(1, Math.round(rect.width));
    const height = Math.max(1, Math.round(rect.height));
    if (width > 1 && height > 1) callback(width, height);
  };
  if ("ResizeObserver" in window) {
    observer = new ResizeObserver(handleResize);
    observer.observe(host);
  } else {
    window.addEventListener("resize", handleResize);
  }
  handleResize();
  return () => {
    observer?.disconnect();
    window.removeEventListener("resize", handleResize);
  };
}

/* --------------------------------------------------------------------------
   Pipeline scene: six glowing stages on a curved track
-------------------------------------------------------------------------- */
export function createPipelineScene({ canvas, reducedMotion = false, onPick = () => {} } = {}) {
  if (!canvas || !canvas.parentElement) {
    throw new Error("Pipeline canvas is missing.");
  }
  const host = canvas.parentElement;
  const renderer = createRenderer(canvas);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(46, 1, 0.1, 140);
  const target = new THREE.Vector3(0, 0.55, -0.05);

  scene.add(new THREE.HemisphereLight(0xa8eee3, 0x03110f, 1.35));
  const keyLight = new THREE.DirectionalLight(0xffffff, 2.4);
  keyLight.position.set(4, 9, 9);
  scene.add(keyLight);
  const tealLight = new THREE.PointLight(0x2dd4bf, 34, 22, 1.8);
  tealLight.position.set(0, 2.2, 2.5);
  scene.add(tealLight);
  const limeLight = new THREE.PointLight(0xc8f169, 20, 18, 1.8);
  limeLight.position.set(-4.5, 2.5, 0.5);
  scene.add(limeLight);

  const grid = new THREE.GridHelper(26, 26, 0x1d7468, 0x0d3b35);
  grid.position.y = -0.78;
  grid.material.transparent = true;
  grid.material.opacity = 0.38;
  grid.material.depthWrite = false;
  scene.add(grid);

  const nodePositions = [
    new THREE.Vector3(-5.6, 0.1, 0.6),
    new THREE.Vector3(-3.36, 0.65, -0.5),
    new THREE.Vector3(-1.12, 0.25, 0.3),
    new THREE.Vector3(1.12, 0.6, -0.5),
    new THREE.Vector3(3.36, 0.15, 0.7),
    new THREE.Vector3(5.6, 0.5, -0.4),
  ];
  const colors = [0x2dd4bf, 0x7dd3fc, 0xc8f169, 0x3fe0c5, 0xf0a33c, 0x9a8cff];
  const labels = ["01 SPEC", "02 NORMALIZE", "03 CATALOG", "04 SERVE", "05 GUARD", "06 AUDIT"];

  const curve = new THREE.CatmullRomCurve3(nodePositions, false, "catmullrom", 0.35);
  const curvePoints = curve.getPoints(180);
  const curveGeometry = new THREE.BufferGeometry().setFromPoints(curvePoints);
  const curveMaterial = new THREE.LineBasicMaterial({
    color: 0x2dd4bf,
    transparent: true,
    opacity: 0.5,
  });
  scene.add(new THREE.Line(curveGeometry, curveMaterial));

  const glowCurveGeometry = new THREE.TubeGeometry(curve, 140, 0.035, 6, false);
  const glowCurveMaterial = new THREE.MeshBasicMaterial({
    color: 0x6ff5df,
    transparent: true,
    opacity: 0.18,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });
  scene.add(new THREE.Mesh(glowCurveGeometry, glowCurveMaterial));

  const hitMeshes = [];
  const nodes = nodePositions.map((position, index) => {
    const group = new THREE.Group();
    group.position.copy(position);

    const material = new THREE.MeshStandardMaterial({
      color: colors[index],
      emissive: colors[index],
      emissiveIntensity: 0.85,
      roughness: 0.3,
      metalness: 0.25,
    });
    const mesh = new THREE.Mesh(new THREE.IcosahedronGeometry(0.46, 1), material);
    mesh.userData.index = index;
    hitMeshes.push(mesh);
    group.add(mesh);

    const cageMaterial = new THREE.LineBasicMaterial({
      color: 0xd9fff6,
      transparent: true,
      opacity: 0.3,
    });
    const cage = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.IcosahedronGeometry(0.62, 1)), cageMaterial);
    group.add(cage);

    const haloMaterial = new THREE.MeshBasicMaterial({
      color: colors[index],
      transparent: true,
      opacity: 0.3,
    });
    const halo = new THREE.Mesh(new THREE.TorusGeometry(0.72, 0.026, 8, 56), haloMaterial);
    halo.rotation.x = Math.PI / 2.6;
    group.add(halo);

    const shadow = new THREE.Mesh(
      new THREE.CircleGeometry(0.62, 32),
      new THREE.MeshBasicMaterial({ color: colors[index], transparent: true, opacity: 0.16, depthWrite: false })
    );
    shadow.rotation.x = -Math.PI / 2;
    shadow.position.y = -0.74 - position.y + 0.01;
    group.add(shadow);

    const label = createLabelSprite(labels[index], {
      scale: 0.56,
      fontSize: 47,
      border: `rgba(${(colors[index] >> 16) & 255}, ${(colors[index] >> 8) & 255}, ${colors[index] & 255}, 0.55)`,
    });
    if (label) {
      label.position.set(0, 1.38, 0);
      group.add(label);
    }

    scene.add(group);
    return {
      group,
      mesh,
      cage,
      halo,
      material,
      haloMaterial,
      color: colors[index],
      phase: index * 0.9,
      scale: 0.9,
      glow: 0.85,
      baseY: position.y,
    };
  });

  const packetMaterial = new THREE.MeshBasicMaterial({ color: 0xd7ff8a });
  const packets = Array.from({ length: 8 }, (_, index) => {
    const mesh = new THREE.Mesh(new THREE.SphereGeometry(0.075, 10, 10), packetMaterial);
    mesh.userData.offset = index / 8;
    scene.add(mesh);
    return mesh;
  });

  const starPositions = new Float32Array(150 * 3);
  for (let i = 0; i < 150; i += 1) {
    starPositions[i * 3] = (Math.random() - 0.5) * 20;
    starPositions[i * 3 + 1] = Math.random() * 6.4 - 0.4;
    starPositions[i * 3 + 2] = (Math.random() - 0.5) * 8 - 0.6;
  }
  const starGeometry = new THREE.BufferGeometry();
  starGeometry.setAttribute("position", new THREE.BufferAttribute(starPositions, 3));
  const starMaterial = new THREE.PointsMaterial({
    color: 0x9be9dc,
    size: 0.045,
    transparent: true,
    opacity: 0.6,
    depthWrite: false,
  });
  scene.add(new THREE.Points(starGeometry, starMaterial));

  let activeStage = 0;
  let visible = false;
  let raf = 0;
  let lastTime = 0;
  let elapsed = 0;
  let destroyed = false;

  const cameraState = {
    yaw: -0.04,
    pitch: 0.4,
    targetYaw: -0.04,
    targetPitch: 0.4,
    dragging: false,
    lastX: 0,
    lastY: 0,
    moved: 0,
  };

  function radiusForAspect(aspect) {
    return 15.5 * Math.max(1, 1.08 / Math.max(0.55, aspect));
  }

  function updateCamera(immediate = false) {
    if (immediate) {
      cameraState.yaw = cameraState.targetYaw;
      cameraState.pitch = cameraState.targetPitch;
    }
    const radius = radiusForAspect(camera.aspect);
    const cp = Math.cos(cameraState.pitch);
    camera.position.set(
      target.x + Math.sin(cameraState.yaw) * cp * radius,
      target.y + Math.sin(cameraState.pitch) * radius,
      target.z + Math.cos(cameraState.yaw) * cp * radius
    );
    camera.lookAt(target);
  }

  function resize(width, height) {
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    updateCamera(true);
    if (reducedMotion) renderFrame(0, true);
  }

  const stopResize = observeCanvas(host, canvas, resize);

  function updateNodes(dt, snap = false) {
    const smoothing = snap ? 1 : 1 - Math.exp(-dt * 9);
    nodes.forEach((node, index) => {
      const active = index === activeStage;
      const targetScale = active ? 1.2 : 0.86;
      const targetGlow = active ? 2.4 : 0.72;
      node.scale += (targetScale - node.scale) * smoothing;
      node.glow += (targetGlow - node.glow) * smoothing;
      const bob = reducedMotion ? 0 : Math.sin(elapsed * 1.25 + node.phase) * 0.07;
      node.group.position.y = node.baseY + bob;
      node.group.scale.setScalar(node.scale);
      node.material.emissiveIntensity = node.glow;
      node.haloMaterial.opacity = active ? 0.92 : 0.28;
      if (!reducedMotion) {
        node.mesh.rotation.y += dt * (active ? 0.65 : 0.22);
        node.mesh.rotation.x += dt * 0.12;
        node.halo.rotation.z += dt * (active ? 0.9 : 0.22);
        node.cage.rotation.y -= dt * 0.16;
      }
    });
  }

  function updatePackets(dt) {
    if (reducedMotion) {
      packets.forEach((packet) => {
        const position = curve.getPointAt(packet.userData.offset % 1);
        packet.position.copy(position);
        packet.visible = false;
      });
      return;
    }
    packets.forEach((packet) => {
      const t = (elapsed * 0.07 + packet.userData.offset) % 1;
      const position = curve.getPointAt(t);
      const pulse = 0.85 + Math.sin(elapsed * 5 + packet.userData.offset * TAU) * 0.18;
      packet.position.copy(position);
      packet.scale.setScalar(pulse);
      packet.visible = true;
    });
  }

  function renderFrame(now = 0, force = false) {
    if (destroyed || (!visible && !force)) return;
    const dt = Math.min(0.05, Math.max(0, (now - lastTime) / 1000 || 0.016));
    lastTime = now;
    elapsed += dt;
    const cameraSmoothing = reducedMotion ? 1 : 1 - Math.exp(-dt * 10);
    cameraState.yaw += (cameraState.targetYaw - cameraState.yaw) * cameraSmoothing;
    cameraState.pitch += (cameraState.targetPitch - cameraState.pitch) * cameraSmoothing;
    updateCamera();
    updateNodes(dt, reducedMotion);
    updatePackets(dt);
    renderer.render(scene, camera);
  }

  function loop(now) {
    raf = 0;
    if (!visible || destroyed) return;
    renderFrame(now);
    if (!reducedMotion) {
      raf = requestAnimationFrame(loop);
    }
  }

  function startLoop() {
    if (raf || !visible || destroyed) return;
    lastTime = performance.now();
    raf = requestAnimationFrame(loop);
  }

  function stopLoop() {
    if (raf) {
      cancelAnimationFrame(raf);
      raf = 0;
    }
  }

  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();

  function updatePointer(event) {
    const rect = canvas.getBoundingClientRect();
    pointer.x = ((event.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1;
    pointer.y = -((event.clientY - rect.top) / Math.max(1, rect.height)) * 2 + 1;
  }

  function pickNode(event) {
    updatePointer(event);
    camera.updateMatrixWorld();
    raycaster.setFromCamera(pointer, camera);
    const hits = raycaster.intersectObjects(hitMeshes, false);
    return hits.length ? hits[0].object.userData.index : null;
  }

  const controller = new AbortController();
  const { signal } = controller;

  canvas.addEventListener(
    "pointerdown",
    (event) => {
      if (event.button !== undefined && event.button !== 0) return;
      cameraState.dragging = true;
      cameraState.moved = 0;
      cameraState.lastX = event.clientX;
      cameraState.lastY = event.clientY;
    },
    { signal }
  );

  window.addEventListener(
    "pointermove",
    (event) => {
      if (!cameraState.dragging) return;
      const dx = event.clientX - cameraState.lastX;
      const dy = event.clientY - cameraState.lastY;
      cameraState.lastX = event.clientX;
      cameraState.lastY = event.clientY;
      cameraState.moved += Math.abs(dx) + Math.abs(dy);
      cameraState.targetYaw = clamp(cameraState.targetYaw - dx * 0.0045, -0.85, 0.85);
      cameraState.targetPitch = clamp(cameraState.targetPitch + dy * 0.0032, 0.16, 0.92);
      if (reducedMotion) {
        cameraState.yaw = cameraState.targetYaw;
        cameraState.pitch = cameraState.targetPitch;
        renderFrame(0, true);
      }
    },
    { signal }
  );

  window.addEventListener(
    "pointerup",
    (event) => {
      if (!cameraState.dragging) return;
      cameraState.dragging = false;
      if (cameraState.moved < 7) {
        const hit = pickNode(event);
        if (hit !== null) onPick(hit);
      }
    },
    { signal }
  );

  canvas.addEventListener(
    "pointermove",
    (event) => {
      if (cameraState.dragging) return;
      const hit = pickNode(event);
      canvas.style.cursor = hit !== null ? "pointer" : "grab";
    },
    { signal, passive: true }
  );

  canvas.addEventListener(
    "pointerleave",
    () => {
      if (!cameraState.dragging) canvas.style.cursor = "grab";
    },
    { signal, passive: true }
  );

  function setStage(index) {
    activeStage = clamp(Number(index) || 0, 0, nodes.length - 1);
    tealLight.color.setHex(colors[activeStage]);
    if (reducedMotion && visible) renderFrame(0, true);
  }

  function setVisible(value) {
    const next = Boolean(value);
    if (visible === next) return;
    visible = next;
    if (visible) {
      lastTime = performance.now();
      if (reducedMotion) renderFrame(lastTime, true);
      else startLoop();
    } else {
      stopLoop();
    }
  }

  function dispose() {
    if (destroyed) return;
    destroyed = true;
    stopLoop();
    controller.abort();
    stopResize();
    disposeObject(scene);
    renderer.dispose();
  }

  updateCamera(true);
  updateNodes(0, true);
  if (reducedMotion) renderFrame(0, true);

  return { setStage, setVisible, dispose };
}

/* --------------------------------------------------------------------------
   Game scene: three-lane track, answer gates and a growing knowledge core
-------------------------------------------------------------------------- */
export function createGameScene({
  canvas,
  reducedMotion = false,
  gameSpeed = 1,
  onGatePass = () => {},
} = {}) {
  if (!canvas || !canvas.parentElement) {
    throw new Error("Game canvas is missing.");
  }
  const host = canvas.parentElement;
  const renderer = createRenderer(canvas);
  const scene = new THREE.Scene();
  scene.fog = new THREE.FogExp2(0x061a18, 0.012);
  const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 130);
  const cameraTarget = new THREE.Vector3(0, 1.3, -5.0);
  const CAMERA_BASE_Z = 12.5;
  const CAMERA_Y = 5.6;

  const LANE_X = [-2.15, 0, 2.15];
  const PLAYER_Y = 1.05;
  const PLAYER_Z = 3.4;
  const GATE_START_Z = -22.5;
  const PASS_Z = PLAYER_Z + 0.35;
  const BASE_SPEED = 4.7 * clamp(Number(gameSpeed) || 1, 0.5, 6);
  const LOCK_MULTIPLIER = 5.5;
  const ANSWER_LETTERS = ["A", "B", "C"];
  const GATE_COLORS = [0x2dd4bf, 0x9a8cff, 0xf0a33c];
  const CHAPTER_COLORS = [0x2dd4bf, 0x9a8cff, 0xc8f169, 0x7dd3fc];
  const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

  scene.add(new THREE.HemisphereLight(0xa2eee2, 0x03110f, 1.4));
  const keyLight = new THREE.DirectionalLight(0xffffff, 2.5);
  keyLight.position.set(4, 10, 8);
  scene.add(keyLight);
  const rimLight = new THREE.PointLight(0x3de0c6, 26, 26, 1.8);
  rimLight.position.set(0, 4.5, -8);
  scene.add(rimLight);

  function createTrackTexture() {
    const colorCanvas = document.createElement("canvas");
    colorCanvas.width = 256;
    colorCanvas.height = 512;
    const ctx = colorCanvas.getContext("2d");
    if (ctx) {
      ctx.fillStyle = "#071d1b";
      ctx.fillRect(0, 0, 256, 512);
      const glow = ctx.createLinearGradient(0, 0, 256, 0);
      glow.addColorStop(0, "rgba(45, 212, 191, 0.16)");
      glow.addColorStop(0.5, "rgba(8, 38, 34, 0.15)");
      glow.addColorStop(1, "rgba(45, 212, 191, 0.16)");
      ctx.fillStyle = glow;
      ctx.fillRect(0, 0, 256, 512);

      ctx.strokeStyle = "rgba(45, 212, 191, 0.32)";
      ctx.lineWidth = 4;
      ctx.setLineDash([42, 46]);
      [95, 161].forEach((x) => {
        ctx.beginPath();
        ctx.moveTo(x, 0);
        ctx.lineTo(x, 512);
        ctx.stroke();
      });

      ctx.setLineDash([]);
      ctx.strokeStyle = "rgba(200, 241, 105, 0.22)";
      ctx.lineWidth = 3;
      [12, 244].forEach((x) => {
        ctx.beginPath();
        ctx.moveTo(x, 0);
        ctx.lineTo(x, 512);
        ctx.stroke();
      });

      ctx.strokeStyle = "rgba(125, 211, 252, 0.08)";
      ctx.lineWidth = 2;
      for (let y = 0; y <= 512; y += 128) {
        ctx.beginPath();
        ctx.moveTo(20, y);
        ctx.lineTo(236, y);
        ctx.stroke();
      }
    }
    const texture = new THREE.CanvasTexture(colorCanvas);
    texture.wrapS = THREE.RepeatWrapping;
    texture.wrapT = THREE.RepeatWrapping;
    texture.repeat.set(1, 10);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = Math.min(8, renderer.capabilities.getMaxAnisotropy());
    return texture;
  }

  const trackTexture = createTrackTexture();
  const track = new THREE.Mesh(
    new THREE.PlaneGeometry(8.2, 70),
    new THREE.MeshBasicMaterial({ map: trackTexture })
  );
  track.rotation.x = -Math.PI / 2;
  track.position.set(0, 0, -22);
  scene.add(track);

  const railMaterial = new THREE.MeshStandardMaterial({
    color: 0x114d43,
    emissive: 0x1d8a78,
    emissiveIntensity: 1.0,
    roughness: 0.4,
    metalness: 0.35,
  });
  [-4.28, 4.28].forEach((x) => {
    const rail = new THREE.Mesh(new THREE.BoxGeometry(0.1, 0.22, 70), railMaterial);
    rail.position.set(x, 0.14, -22);
    scene.add(rail);
  });

  const starPositions = new Float32Array(170 * 3);
  for (let i = 0; i < 170; i += 1) {
    starPositions[i * 3] = (Math.random() - 0.5) * 34;
    starPositions[i * 3 + 1] = Math.random() * 13 + 1;
    starPositions[i * 3 + 2] = -Math.random() * 45 + 6;
  }
  const starGeometry = new THREE.BufferGeometry();
  starGeometry.setAttribute("position", new THREE.BufferAttribute(starPositions, 3));
  scene.add(
    new THREE.Points(
      starGeometry,
      new THREE.PointsMaterial({
        color: 0x9be9dc,
        size: 0.075,
        transparent: true,
        opacity: 0.6,
        depthWrite: false,
        fog: false,
      })
    )
  );

  // Player core
  const player = new THREE.Group();
  player.position.set(LANE_X[1], PLAYER_Y, PLAYER_Z);
  scene.add(player);

  const coreMaterial = new THREE.MeshStandardMaterial({
    color: 0x2dd4bf,
    emissive: 0x2dd4bf,
    emissiveIntensity: 1.6,
    roughness: 0.24,
    metalness: 0.2,
  });
  const coreMesh = new THREE.Mesh(new THREE.IcosahedronGeometry(0.5, 1), coreMaterial);
  player.add(coreMesh);

  const wireMesh = new THREE.Mesh(
    new THREE.IcosahedronGeometry(0.68, 1),
    new THREE.MeshBasicMaterial({ color: 0xc8f169, wireframe: true, transparent: true, opacity: 0.55 })
  );
  player.add(wireMesh);

  const playRing1 = new THREE.Mesh(
    new THREE.TorusGeometry(0.86, 0.022, 8, 56),
    new THREE.MeshBasicMaterial({ color: 0xc8f169, transparent: true, opacity: 0.85 })
  );
  playRing1.rotation.set(1.12, -0.2, 0);
  player.add(playRing1);

  const playRing2 = new THREE.Mesh(
    new THREE.TorusGeometry(0.96, 0.018, 8, 56),
    new THREE.MeshBasicMaterial({ color: 0x7dd3fc, transparent: true, opacity: 0.6 })
  );
  playRing2.rotation.set(0.42, 1.15, 0.3);
  player.add(playRing2);

  const playerGlow = new THREE.Mesh(
    new THREE.SphereGeometry(0.98, 20, 20),
    new THREE.MeshBasicMaterial({
      color: 0x2dd4bf,
      transparent: true,
      opacity: 0.075,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    })
  );
  player.add(playerGlow);

  const playerLight = new THREE.PointLight(0x84f3df, 20, 10, 1.8);
  playerLight.position.set(0, 0.5, 0);
  player.add(playerLight);

  // Answer gates
  const gateGroup = new THREE.Group();
  gateGroup.position.z = GATE_START_Z;
  scene.add(gateGroup);
  const gateFrames = LANE_X.map((lanePosition, index) => {
    const group = new THREE.Group();
    group.position.x = lanePosition;
    const color = GATE_COLORS[index];
    const frameMaterial = new THREE.MeshStandardMaterial({
      color,
      emissive: color,
      emissiveIntensity: 1.05,
      roughness: 0.32,
      metalness: 0.25,
      transparent: true,
      opacity: 1,
    });
    const postGeometry = new THREE.BoxGeometry(0.085, 2.3, 0.085);
    const left = new THREE.Mesh(postGeometry, frameMaterial);
    left.position.set(-0.82, 1.15, 0);
    const right = new THREE.Mesh(postGeometry, frameMaterial);
    right.position.set(0.82, 1.15, 0);
    const top = new THREE.Mesh(new THREE.BoxGeometry(1.725, 0.085, 0.085), frameMaterial);
    top.position.set(0, 2.3, 0);
    const panelMaterial = new THREE.MeshBasicMaterial({
      color,
      transparent: true,
      opacity: 0.07,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const panel = new THREE.Mesh(new THREE.PlaneGeometry(1.56, 2.2), panelMaterial);
    panel.position.set(0, 1.15, 0);
    group.add(left, right, top, panel);

    const hex = color.toString(16).padStart(6, "0");
    const label = createLabelSprite(ANSWER_LETTERS[index], {
      width: 256,
      height: 256,
      fontSize: 150,
      fontWeight: 800,
      scale: 0.86,
      circle: true,
      fg: "#f4fff9",
      bg: "rgba(4, 22, 20, 0.9)",
      border: `rgba(${parseInt(hex.slice(0, 2), 16)}, ${parseInt(hex.slice(2, 4), 16)}, ${parseInt(hex.slice(4, 6), 16)}, 0.85)`,
    });
    if (label) {
      label.position.set(0, 2.98, 0);
      group.add(label);
    }
    gateGroup.add(group);
    return { group, material: frameMaterial, panelMaterial, color };
  });
  gateGroup.visible = false;

  // Knowledge core constellation
  const coreGroup = new THREE.Group();
  coreGroup.position.set(0, 6.35, -2.4);
  scene.add(coreGroup);

  const hubMaterial = new THREE.MeshStandardMaterial({
    color: 0xc8f169,
    emissive: 0xa8e85c,
    emissiveIntensity: 1.6,
    roughness: 0.25,
    metalness: 0.2,
  });
  coreGroup.add(new THREE.Mesh(new THREE.IcosahedronGeometry(0.26, 1), hubMaterial));
  const hubCage = new THREE.LineSegments(
    new THREE.EdgesGeometry(new THREE.IcosahedronGeometry(0.56, 1)),
    new THREE.LineBasicMaterial({ color: 0xb8fff2, transparent: true, opacity: 0.34 })
  );
  coreGroup.add(hubCage);
  const coreRing1 = new THREE.Mesh(
    new THREE.TorusGeometry(0.86, 0.013, 6, 48),
    new THREE.MeshBasicMaterial({ color: 0xc8f169, transparent: true, opacity: 0.45 })
  );
  coreRing1.rotation.x = 1.25;
  coreGroup.add(coreRing1);
  const coreRing2 = new THREE.Mesh(
    new THREE.TorusGeometry(1.0, 0.011, 6, 48),
    new THREE.MeshBasicMaterial({ color: 0x2dd4bf, transparent: true, opacity: 0.35 })
  );
  coreRing2.rotation.set(0.5, 1.1, 0.3);
  coreGroup.add(coreRing2);
  const neuronGroup = new THREE.Group();
  coreGroup.add(neuronGroup);

  function setCore(results = []) {
    disposeObject(neuronGroup);
    neuronGroup.clear();
    const total = 12;
    results.forEach((result, index) => {
      if (result === null || result === undefined) return;
      const chapter = index < 3 ? 0 : index < 7 ? 1 : index < 10 ? 2 : 3;
      const color = result === true ? CHAPTER_COLORS[chapter] : 0xf0a33c;
      const y = total > 1 ? 1 - (index / (total - 1)) * 2 : 0;
      const ringRadius = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = index * GOLDEN_ANGLE + 0.8;
      const radius = 1.55;
      const position = new THREE.Vector3(
        Math.cos(theta) * ringRadius * radius,
        y * radius,
        Math.sin(theta) * ringRadius * radius
      );
      const neuron = new THREE.Mesh(
        new THREE.SphereGeometry(0.115, 12, 12),
        new THREE.MeshBasicMaterial({ color, fog: false })
      );
      neuron.position.copy(position);
      neuronGroup.add(neuron);
      const linkGeometry = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 0, 0), position]);
      const link = new THREE.Line(
        linkGeometry,
        new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.5, fog: false })
      );
      neuronGroup.add(link);
    });
  }

  // Particle bursts for correct / wrong feedback
  const bursts = Array.from({ length: 28 }, () => {
    const mesh = new THREE.Mesh(
      new THREE.SphereGeometry(0.055, 6, 6),
      new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0, fog: false })
    );
    mesh.visible = false;
    scene.add(mesh);
    return { mesh, velocity: new THREE.Vector3(), life: 0, maxLife: 0 };
  });

  function burstAt(position, color) {
    let launched = 0;
    for (const particle of bursts) {
      if (particle.life > 0) continue;
      particle.mesh.position.copy(position);
      particle.mesh.position.x += (Math.random() - 0.5) * 0.5;
      particle.mesh.position.y += (Math.random() - 0.5) * 0.4;
      particle.mesh.position.z += (Math.random() - 0.5) * 0.4;
      particle.velocity.set((Math.random() - 0.5) * 4.6, Math.random() * 3.4 + 0.4, (Math.random() - 0.5) * 4.6);
      particle.maxLife = 0.55 + Math.random() * 0.45;
      particle.life = particle.maxLife;
      particle.mesh.material.color.setHex(color);
      particle.mesh.material.opacity = 0.95;
      particle.mesh.scale.setScalar(0.8 + Math.random() * 0.9);
      particle.mesh.visible = true;
      launched += 1;
      if (launched >= 24) break;
    }
  }

  function updateBursts(dt) {
    for (const particle of bursts) {
      if (particle.life <= 0) continue;
      particle.life -= dt;
      if (particle.life <= 0) {
        particle.mesh.visible = false;
        particle.mesh.material.opacity = 0;
        continue;
      }
      particle.velocity.y -= dt * 2.2;
      particle.mesh.position.addScaledVector(particle.velocity, dt);
      particle.mesh.material.opacity = Math.max(0, particle.life / particle.maxLife);
    }
  }

  let currentLane = 1;
  let targetX = LANE_X[1];
  let gateZ = GATE_START_Z;
  let running = false;
  let resolved = true;
  let locked = false;
  let passed = false;
  let visible = false;
  let destroyed = false;
  let raf = 0;
  let lastTime = 0;
  let coreFlash = 0;

  function updateGateHighlight() {
    gateFrames.forEach((frame, index) => {
      const chosen = locked && index === currentLane;
      frame.material.color.setHex(chosen ? 0xc8f169 : frame.color);
      frame.material.emissive.setHex(chosen ? 0xc8f169 : frame.color);
      frame.material.emissiveIntensity = chosen ? 2.8 : locked ? 0.45 : 1.05;
      frame.material.opacity = locked && !chosen ? 0.42 : 1;
      frame.panelMaterial.color.setHex(chosen ? 0xc8f169 : frame.color);
      frame.panelMaterial.opacity = chosen ? 0.19 : locked && !chosen ? 0.025 : 0.07;
      frame.group.scale.setScalar(chosen ? 1.06 : 1);
    });
  }

  function resetGateHighlight() {
    gateFrames.forEach((frame) => {
      frame.material.color.setHex(frame.color);
      frame.material.emissive.setHex(frame.color);
      frame.material.emissiveIntensity = 1.05;
      frame.material.opacity = 1;
      frame.panelMaterial.color.setHex(frame.color);
      frame.panelMaterial.opacity = 0.07;
      frame.group.scale.setScalar(1);
    });
  }

  function startQuestion() {
    currentLane = 1;
    targetX = LANE_X[1];
    player.position.x = LANE_X[1];
    locked = false;
    resolved = false;
    passed = false;
    gateZ = GATE_START_Z;
    gateGroup.position.z = gateZ;
    gateGroup.visible = true;
    resetGateHighlight();
    running = true;
    if (visible && !raf) {
      lastTime = performance.now();
      raf = requestAnimationFrame(animate);
    }
  }

  function setLane(lane) {
    currentLane = clamp(Math.round(Number(lane) || 0), 0, 2);
    targetX = LANE_X[currentLane];
  }

  function lockLane(lane) {
    setLane(lane);
    locked = true;
    updateGateHighlight();
  }

  function resolve(correct) {
    if (resolved) return;
    resolved = true;
    running = false;
    locked = false;
    gateGroup.visible = false;
    coreFlash = 1;
    burstAt(player.position, correct ? 0xc8f169 : 0xf0a33c);
  }

  function stop() {
    running = false;
    resolved = true;
    gateGroup.visible = false;
  }

  function updateCameraLayout() {
    camera.position.y = CAMERA_Y;
    camera.position.z = CAMERA_BASE_Z;
    camera.lookAt(cameraTarget);
  }

  function resize(width, height) {
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.fov = 50 + Math.max(0, 1 - camera.aspect) * 20;
    camera.updateProjectionMatrix();
    updateCameraLayout();
  }

  const stopResize = observeCanvas(host, canvas, resize);

  function animate(now) {
    raf = 0;
    if (!visible || destroyed) return;
    const dt = Math.min(0.05, Math.max(0.0001, (now - lastTime) / 1000 || 0.016));
    lastTime = now;

    if (reducedMotion) {
      player.position.x = targetX;
    } else {
      player.position.x += (targetX - player.position.x) * (1 - Math.exp(-dt * 9));
      player.position.y = PLAYER_Y + Math.sin(now * 0.0022) * 0.055;
      coreMesh.rotation.y += dt * 0.55;
      coreMesh.rotation.x += dt * 0.14;
      wireMesh.rotation.y -= dt * 0.42;
      playRing1.rotation.z += dt * 0.85;
      playRing2.rotation.z -= dt * 0.65;
      coreGroup.rotation.y += dt * 0.2;
      coreGroup.position.y = 6.35 + Math.sin(now * 0.0013) * 0.08;
    }
    if (reducedMotion) {
      coreGroup.rotation.y = 0.35;
      coreRing1.rotation.z = 0.4;
      coreRing2.rotation.z = -0.5;
    } else {
      coreRing1.rotation.z += dt * 0.22;
      coreRing2.rotation.z -= dt * 0.18;
    }
    hubCage.rotation.y += reducedMotion ? 0 : dt * 0.18;

    if (running && !resolved) {
      const speed = BASE_SPEED * (locked ? LOCK_MULTIPLIER : 1);
      gateZ += speed * dt;
      gateGroup.position.z = gateZ;
      if (!reducedMotion) {
        trackTexture.offset.y = (trackTexture.offset.y + dt * speed * 0.04) % 1;
      }
      if (!passed && gateZ >= PASS_Z) {
        passed = true;
        running = false;
        onGatePass(currentLane);
      }
    }

    coreFlash = Math.max(0, coreFlash - dt * 2.4);
    hubMaterial.emissiveIntensity = 1.6 + coreFlash * 2.8;
    updateBursts(dt);

    const cameraFollow = reducedMotion ? 1 : 1 - Math.exp(-dt * 4.2);
    const wantedX = player.position.x * 0.22;
    camera.position.x += (wantedX - camera.position.x) * cameraFollow;
    camera.lookAt(cameraTarget.x + camera.position.x * 0.35, cameraTarget.y, cameraTarget.z);
    renderer.render(scene, camera);

    if (visible && !destroyed) {
      raf = requestAnimationFrame(animate);
    }
  }

  function setVisible(value) {
    const next = Boolean(value);
    if (visible === next) {
      if (next && !raf && !destroyed) {
        lastTime = performance.now();
        raf = requestAnimationFrame(animate);
      }
      return;
    }
    visible = next;
    if (visible) {
      lastTime = performance.now();
      if (!raf && !destroyed) raf = requestAnimationFrame(animate);
    } else if (raf) {
      cancelAnimationFrame(raf);
      raf = 0;
    }
  }

  function dispose() {
    if (destroyed) return;
    destroyed = true;
    if (raf) {
      cancelAnimationFrame(raf);
      raf = 0;
    }
    stopResize();
    disposeObject(scene);
    renderer.dispose();
  }

  updateCameraLayout();
  setCore([]);

  return { startQuestion, setLane, lockLane, resolve, stop, setCore, setVisible, dispose };
}
