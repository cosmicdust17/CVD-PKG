<script setup lang="ts">
import { ref } from "vue";
import { onReady, onShow } from "@dcloudio/uni-app";
import { requireAuth } from "@/stores/auth";
import PageHero from "@/components/PageHero.vue";
import TextbookGraph from "@/components/TextbookGraph.vue";
import RoleNav from "@/components/RoleNav.vue";

const textbook = ref<InstanceType<typeof TextbookGraph> | null>(null);
let ready = false;
function loadGraph() {
  if (!requireAuth("knowledge_admin")) return;
  void textbook.value?.load();
}
onReady(() => {
  ready = true;
  loadGraph();
});
onShow(() => {
  if (ready) loadGraph();
});
function go(path: string) {
  uni.navigateTo({ url: "/subpackages/knowledge-admin/" + path });
}
</script>

<template>
  <view class="page with-nav knowledge-home">
    <PageHero title="专业知识库" subtitle="浏览已发布的教材关系与出处" badge="知识库管理员" />
    <TextbookGraph ref="textbook" />
    <view class="actions knowledge-actions">
      <button class="outline" @tap="go('relations')">关系管理</button>
    </view>
    <RoleNav active="graph" />
  </view>
</template>
