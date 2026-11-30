<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

const props = defineProps({
  graph: { type: Object, required: true },
  selectedId: { type: String, default: "" },
});
const emit = defineEmits(["select"]);

const NW = 160;
const NH = 48;
const VGAP = 10;
const HGAP = 40;
const PAD = 32;
const TOP = 40;

const wrap = ref(null);
const svg = ref(null);
const view = ref({ x: 0, y: 0, w: 960, h: 420 });
const hovered = ref("");
const dragging = ref(false);
let dragStart = null;
let observer = null;

const layout = computed(() => {
  const groups = props.graph.groups || [];
  const nodes = props.graph.nodes || [];
  const pos = new Map();
  const lanes = groups.map((group, gi) => {
    const list = nodes
      .filter((n) => n.group === group.id)
      .sort((a, b) => b.fanIn - a.fanIn || b.loc - a.loc || a.id.localeCompare(b.id));
    const x = PAD + gi * (NW + HGAP);
    list.forEach((node, ni) => pos.set(node.id, { x, y: TOP + ni * (NH + VGAP), node }));
    return { id: group.id, x, list };
  });
  const width = PAD * 2 + groups.length * NW + Math.max(0, groups.length - 1) * HGAP;
  const rows = Math.max(1, ...lanes.map((lane) => lane.list.length));
  const height = TOP + rows * (NH + VGAP) + PAD;

  const edges = (props.graph.edges || [])
    .map((edge) => {
      const from = pos.get(edge.from);
      const to = pos.get(edge.to);
      if (!from || !to) return null;
      const x1 = from.x + NW;
      const y1 = from.y + NH / 2;
      const x2 = to.x;
      const y2 = to.y + NH / 2;
      let d;
      if (from.x === to.x) {
        // 同一列：沿左侧留白绕过去，避免压在方块上
        const gutter = from.x - 26;
        d = `M ${from.x} ${y1} C ${gutter} ${y1}, ${gutter} ${y2}, ${to.x} ${y2}`;
      } else if (x2 <= x1) {
        // 指向左边的列：从右侧出去再绕回来
        const bend = 46;
        d = `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`;
      } else {
        const bend = Math.max(24, (x2 - x1) / 2);
        d = `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`;
      }
      return {
        ...edge,
        d,
        strokeWidth: 1 + Math.min(edge.weight, 8) * 0.45,
        opacity: 0.28 + Math.min(edge.weight, 6) * 0.07,
      };
    })
    .filter(Boolean);

  return { lanes, pos, edges, width, height };
});

const activeId = computed(() => hovered.value || props.selectedId);

const activeEdges = computed(() => {
  const id = activeId.value;
  if (!id) return new Set();
  return new Set(
    layout.value.edges.filter((e) => e.from === id || e.to === id).map((e) => `${e.from}>${e.to}`)
  );
});

const activeNodes = computed(() => {
  const id = activeId.value;
  if (!id) return null;
  const set = new Set([id]);
  layout.value.edges.forEach((e) => {
    if (e.from === id) set.add(e.to);
    if (e.to === id) set.add(e.from);
  });
  return set;
});

function textWidth(text, size) {
  let total = 0;
  for (const ch of text) total += ch.charCodeAt(0) > 0x2e80 ? size : size * 0.56;
  return total;
}

function fitText(text, maxPx, size) {
  if (textWidth(text, size) <= maxPx) return text;
  let out = "";
  for (const ch of text) {
    if (textWidth(out + ch + "…", size) > maxPx) break;
    out += ch;
  }
  return out ? out + "…" : text.slice(0, 1);
}

function fmtLoc(loc) {
  if (loc >= 10000) return `${Math.round(loc / 1000)}k`;
  if (loc >= 1000) return `${(loc / 1000).toFixed(1)}k`;
  return String(loc);
}

// ------------------------------------------------------------ 视图控制

function svgSize() {
  const rect = svg.value?.getBoundingClientRect();
  return rect && rect.width > 0 ? rect : { width: 960, height: 420, left: 0, top: 0 };
}

function fit() {
  const rect = svgSize();
  const { width, height } = layout.value;
  const ratio = rect.height / Math.max(1, rect.width);
  if (rect.width < 560) {
    // 手机上整张图会小到看不清，先给一个可读比例，靠拖动看全局
    const w = Math.max(680, Math.min(width + 8, 820));
    view.value = { x: -10, y: -10, w, h: w * ratio };
    return;
  }
  let w = width + 16;
  let h = w * ratio;
  if (h < height + 12) {
    h = height + 12;
    w = h / ratio;
  }
  view.value = { x: (width - w) / 2, y: (height - h) / 2, w, h };
}

function zoom(factor, clientX, clientY) {
  const rect = svgSize();
  const cur = view.value;
  const px = clientX == null ? cur.x + cur.w / 2 : cur.x + ((clientX - rect.left) / rect.width) * cur.w;
  const py = clientY == null ? cur.y + cur.h / 2 : cur.y + ((clientY - rect.top) / rect.height) * cur.h;
  const w = Math.min(Math.max(cur.w / factor, 160), layout.value.width * 3 + 400);
  const h = w * (rect.height / Math.max(1, rect.width));
  view.value = {
    x: px - ((px - cur.x) / cur.w) * w,
    y: py - ((py - cur.y) / cur.h) * h,
    w,
    h,
  };
}

function onWheel(event) {
  event.preventDefault();
  zoom(event.deltaY < 0 ? 1.12 : 1 / 1.12, event.clientX, event.clientY);
}

function onPointerDown(event) {
  if (event.button !== 0) return;
  dragging.value = true;
  dragStart = { x: event.clientX, y: event.clientY, view: { ...view.value } };
  svg.value?.setPointerCapture?.(event.pointerId);
}

function onPointerMove(event) {
  if (!dragging.value || !dragStart) return;
  const rect = svgSize();
  const dx = event.clientX - dragStart.x;
  const dy = event.clientY - dragStart.y;
  view.value = {
    ...view.value,
    x: dragStart.view.x - (dx / Math.max(1, rect.width)) * dragStart.view.w,
    y: dragStart.view.y - (dy / Math.max(1, rect.height)) * dragStart.view.h,
  };
}

function onPointerUp() {
  dragging.value = false;
  dragStart = null;
}

function reset() {
  hovered.value = "";
  emit("select", "");
  fit();
}

watch(() => props.graph, () => fit(), { flush: "post" });

onMounted(() => {
  fit();
  if (typeof ResizeObserver !== "undefined" && wrap.value) {
    observer = new ResizeObserver(() => fit());
    observer.observe(wrap.value);
  }
});

onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <div ref="wrap" class="diagram">
    <svg
      ref="svg"
      :class="{ dragging }"
      :viewBox="`${view.x} ${view.y} ${view.w} ${view.h}`"
      role="img"
      :aria-label="`模块依赖图，共 ${graph.nodes.length} 个模块`"
      @wheel="onWheel"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerUp"
      @pointerleave="onPointerUp"
      @dblclick="reset"
    >
      <g class="edges">
        <path
          v-for="edge in layout.edges"
          :key="`${edge.from}>${edge.to}`"
          :d="edge.d"
          fill="none"
          vector-effect="non-scaling-stroke"
          :stroke-width="edge.strokeWidth"
          :opacity="activeId ? (activeEdges.has(`${edge.from}>${edge.to}`) ? 0.95 : 0.08) : edge.opacity"
        />
      </g>

      <g class="nodes">
        <g
          v-for="lane in layout.lanes"
          :key="lane.id"
          :transform="`translate(${lane.x}, 12)`"
        >
          <text class="lane-title" :x="0" y="12">{{ fitText(lane.id, NW, 11) }}</text>
          <line :x1="0" :y1="20" :x2="NW" :y2="20" />
        </g>

        <g
          v-for="item in [...layout.pos.values()]"
          :key="item.node.id"
          class="node"
          :class="{
            active: activeId === item.node.id,
            dim: activeNodes && !activeNodes.has(item.node.id),
          }"
          :transform="`translate(${item.x}, ${item.y})`"
          tabindex="0"
          role="button"
          :aria-label="`${item.node.id}，${item.node.files} 个文件`"
          @pointerdown.stop
          @click.stop="emit('select', item.node.id)"
          @mouseenter="hovered = item.node.id"
          @mouseleave="hovered = ''"
          @keydown.enter="emit('select', item.node.id)"
        >
          <rect
            :width="NW"
            :height="NH"
            rx="8"
            :class="['box', { cycle: item.node.cycle }]"
          />
          <text class="label" x="12" :y="23" :font-size="12.5">
            {{ fitText(item.node.label, item.node.cycle ? NW - 46 : NW - 20, 12.5) }}
          </text>
          <text class="meta" x="12" :y="39" :font-size="10.5">
            {{ item.node.files }} 文件 · {{ fmtLoc(item.node.loc) }} 行
          </text>
          <text v-if="item.node.cycle" class="badge" :x="NW - 10" :y="23" text-anchor="end" :font-size="9.5">
            循环
          </text>
        </g>
      </g>
    </svg>

    <div class="toolbar">
      <button class="btn sm" type="button" title="放大" @click="zoom(1.25)">＋</button>
      <button class="btn sm" type="button" title="缩小" @click="zoom(1 / 1.25)">－</button>
      <button class="btn sm" type="button" title="适应窗口" @click="fit">适应</button>
    </div>
  </div>
</template>

<style scoped>
.edges path {
  stroke: var(--muted);
  transition: opacity 0.12s;
}

.nodes .lane-title {
  fill: var(--muted);
  letter-spacing: 0.4px;
}

.nodes line {
  stroke: var(--line);
  stroke-width: 1;
}

.box {
  fill: var(--hover);
  stroke: var(--line);
  stroke-width: 1;
  transition: stroke 0.12s, fill 0.12s;
}

.box.cycle {
  stroke-dasharray: 4 3;
}

.node {
  cursor: pointer;
  outline: none;
}

.node:hover .box,
.node:focus-visible .box,
.node.active .box {
  stroke: var(--fg);
}

.node.dim {
  opacity: 0.35;
}

.label {
  fill: var(--fg);
  font-family: ui-monospace, "SF Mono", Consolas, monospace;
}

.meta,
.badge {
  fill: var(--muted);
}

.badge {
  letter-spacing: 0.5px;
}
</style>

