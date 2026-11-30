<script setup>
defineProps({
  node: { type: Object, required: true },
});
const emit = defineEmits(["select", "close"]);
</script>

<template>
  <section class="detail">
    <header>
      <h3>{{ node.label }}</h3>
      <button class="btn sm" type="button" @click="emit('close')">关闭</button>
    </header>
    <p class="meta">{{ node.id }}</p>

    <dl>
      <dt>文件</dt>
      <dd>{{ node.files }} 个，示例 <code>{{ node.example }}</code></dd>
      <dt>代码量</dt>
      <dd>{{ node.loc.toLocaleString() }} 行</dd>
      <dt>依赖</dt>
      <dd>
        <span v-if="!node.imports.length">没有指向其它模块的依赖</span>
        <span v-else class="chips">
          <button v-for="id in node.imports" :key="id" class="chip" type="button" @click="emit('select', id)">
            {{ id }}
          </button>
        </span>
      </dd>
      <dt>被依赖</dt>
      <dd>
        <span v-if="!node.importedBy.length">没有其它模块引用它</span>
        <span v-else class="chips">
          <button v-for="id in node.importedBy" :key="id" class="chip" type="button" @click="emit('select', id)">
            {{ id }}
          </button>
        </span>
      </dd>
      <template v-if="node.folded.length">
        <dt>包含</dt>
        <dd>
          已合并的小模块：
          <span class="chips" style="margin-top: 6px">
            <span v-for="id in node.folded" :key="id" class="chip">{{ id }}</span>
          </span>
        </dd>
      </template>
    </dl>

    <p v-if="node.cycle" class="notice" style="margin: 12px 0 0">
      <b>循环依赖：</b>这个模块和别的模块互相引用，改一边容易牵动另一边。
    </p>
  </section>
</template>
