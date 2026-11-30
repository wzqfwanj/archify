<script setup>
import { computed, ref } from "vue";
import UploadCard from "./components/UploadCard.vue";
import GraphView from "./components/GraphView.vue";
import NodeDetail from "./components/NodeDetail.vue";

const graph = ref(null);
const loading = ref(false);
const error = ref("");
const selectedId = ref("");

const selected = computed(
  () => graph.value?.nodes.find((node) => node.id === selectedId.value) || null
);

const cycleNodes = computed(() => {
  const seen = new Set();
  (graph.value?.findings || []).forEach((finding) => finding.nodes.forEach((id) => seen.add(id)));
  return seen;
});

const externals = computed(() => (graph.value?.meta.externals || []).slice(0, 8));

const languages = computed(() => {
  const map = graph.value?.meta.languages || {};
  return Object.entries(map)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 4)
    .map(([lang, count]) => `${lang} ${count}`);
});

async function analyze(file) {
  loading.value = true;
  error.value = "";
  selectedId.value = "";
  const body = new FormData();
  body.append("file", file);
  try {
    const res = await fetch("api/analyze", { method: "POST", body });
    if (res.status === 401) {
      error.value = "需要登录：刷新页面重新输入账号密码。";
      return;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      error.value = data.error || `分析失败（HTTP ${res.status}）。`;
      return;
    }
    graph.value = data.graph;
  } catch (err) {
    error.value = `请求没有发出去：${err?.message || err}`;
  } finally {
    loading.value = false;
  }
}

function reset() {
  graph.value = null;
  selectedId.value = "";
  error.value = "";
}

function select(id) {
  selectedId.value = selectedId.value === id ? "" : id;
}
</script>

<template>
  <main>
    <header class="head">
      <div>
        <h1>Archify 架构图</h1>
        <p class="sub">上传源码压缩包，生成可交互的模块依赖架构图</p>
      </div>
      <button v-if="graph" class="btn" type="button" @click="reset">重新上传</button>
    </header>

    <div class="content">
      <p v-if="error" class="notice error"><b>没成功：</b>{{ error }}</p>

      <UploadCard v-if="!graph" :loading="loading" @file="analyze" />

      <template v-else>
        <p class="notice">
          <b>{{ graph.meta.name }}</b> · 已解析 {{ graph.meta.parsed }} / {{ graph.meta.files }} 个文件，
          按 {{ graph.meta.depth }} 层目录聚合成 {{ graph.meta.modules }} 个模块（小的并入「其余」），
          忽略依赖目录、测试与图片。
        </p>

        <ul class="stats">
          <li><b>{{ graph.meta.files }}</b><span>源码文件</span></li>
          <li><b>{{ graph.meta.modules }}</b><span>模块</span></li>
          <li><b>{{ graph.meta.edges }}</b><span>依赖关系</span></li>
          <li><b>{{ cycleNodes.size }}</b><span>循环依赖</span></li>
        </ul>

        <p v-if="graph.findings.length" class="notice">
          <b>发现 {{ graph.findings.length }} 组循环依赖：</b>
          <ul>
            <li v-for="(finding, index) in graph.findings" :key="index">
              {{ finding.nodes.join(" ⇄ ") }}
            </li>
          </ul>
        </p>

        <GraphView :graph="graph" :selected-id="selectedId" @select="select" />

        <p class="legend">
          <span><i></i>模块依赖，线越粗依赖越密</span>
          <span><i class="dash"></i>虚线框＝循环依赖</span>
          <span>滚轮缩放 · 拖动平移 · 点模块看详情</span>
        </p>

        <NodeDetail v-if="selected" :node="selected" @select="select" @close="select(selectedId)" />

        <p v-if="externals.length" class="legend" style="margin-top: 14px">
          <span>外部依赖：</span>
          <span v-for="item in externals" :key="item.name">{{ item.name }} ×{{ item.count }}</span>
        </p>

        <details v-if="languages.length" class="hint-block">
          <summary>分析口径</summary>
          <p>
            语言分布：{{ languages.join(" · ") }}。只统计源码之间的 import / require / from，
            第三方包记为「外部依赖」，动态拼接的路径无法静态解析，会略过。
          </p>
        </details>
      </template>
    </div>
  </main>
</template>
