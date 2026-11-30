<script setup>
import { ref } from "vue";

defineProps({ loading: { type: Boolean, default: false } });
const emit = defineEmits(["file"]);

const drag = ref(false);
const input = ref(null);
const error = ref("");

const MAX = 50 * 1024 * 1024;

function pick() {
  input.value?.click();
}

function accept(file) {
  error.value = "";
  if (!file) return;
  const name = (file.name || "").toLowerCase();
  if (![".zip", ".tar", ".tar.gz", ".tgz"].some((ext) => name.endsWith(ext))) {
    error.value = "只支持 .zip / .tar.gz / .tgz 压缩包。";
    return;
  }
  if (file.size > MAX) {
    error.value = "压缩包超过 50 MB，先删掉依赖目录或图片再打包。";
    return;
  }
  emit("file", file);
}

function onDrop(event) {
  drag.value = false;
  accept(event.dataTransfer?.files?.[0]);
}

function onChange(event) {
  accept(event.target.files?.[0]);
  event.target.value = "";
}
</script>

<template>
  <div
    class="zone"
    :class="{ drag }"
    @dragover.prevent="drag = true"
    @dragleave.prevent="drag = false"
    @drop.prevent="onDrop"
  >
    <strong>把源码压缩包拖进来</strong>
    <p class="hint">zip / tar.gz，最大 50 MB。不会上传到任何第三方服务。</p>
    <button class="btn primary" type="button" :disabled="loading" @click="pick">
      {{ loading ? "正在解析…" : "选择文件" }}
    </button>
    <input ref="input" type="file" accept=".zip,.tar,.gz,.tgz" hidden @change="onChange" />
    <p v-if="error" class="hint-block">{{ error }}</p>
    <p class="hint-block">
      分析会忽略 node_modules、dist、docs、测试与图片，只保留源码之间的 import 关系。<br />
      支持 Python / JavaScript / TypeScript / Vue / Go / Java / C / C#。
    </p>
  </div>
</template>
