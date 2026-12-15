<script setup lang="ts">
import { computed, ref } from "vue";
import { onLoad, onShow } from "@dcloudio/uni-app";
import { api, query, dateText } from "@/utils/request";
import { requireAuth } from "@/stores/auth";
import type { Entity, KnowledgeOverview } from "@/types";
import PageHero from "@/components/PageHero.vue";
import AppIcon from "@/components/AppIcon.vue";
import RoleNav from "@/components/RoleNav.vue";
const rows = ref<Entity[]>([]),
  stats = ref<KnowledgeOverview | null>(null),
  q = ref(""),
  kind = ref(""),
  error = ref(""),
  busy = ref(false),
  full = ref(false);
const kinds = ["全部", "舌象特征", "症状", "证候"];
const visibleRows = computed(() => full.value ? rows.value : rows.value.slice(0, 4));
onLoad((options) => {
  if (options?.view !== "all") return;
  full.value = true;
  q.value = options.q || "";
  kind.value = options.kind || "";
  uni.setNavigationBarTitle({ title: "完整文档" });
});
onShow(() => {
  if (requireAuth("knowledge_admin")) load();
});
async function load() {
  busy.value = true;
  error.value = "";
  try {
    const [a, b] = await Promise.all([
      api<{ items: Entity[] }>(
        "/knowledge/entities" + query({ q: q.value, kind: kind.value }),
      ),
      full.value ? Promise.resolve(null) : api<KnowledgeOverview>("/knowledge/overview"),
    ]);
    rows.value = a.items;
    stats.value = b;
  } catch (e) {
    error.value = e instanceof Error ? e.message : "读取失败";
  } finally {
    busy.value = false;
  }
}
function filter(value: string) {
  kind.value = value === "全部" ? "" : value;
  load();
}
function go(url: string) {
  uni.navigateTo({ url: "/subpackages/knowledge-admin/" + url });
}
const label = (s: string) =>
  ({ draft: "草稿", pending: "待审核", published: "已发布" })[s] || s;
</script>
<template>
  <view class="page knowledge-home" :class="{ 'with-nav library-overview': !full }"
    ><PageHero
      v-if="!full"
      title="专业知识管理"
      subtitle="统一管理知识内容与来源"
      badge="知识库管理员" /><view class="row search"
      ><AppIcon name="search" :size="36" /><input
        v-model="q"
        placeholder="搜索知识条目"
        @confirm="load"
      /><text class="link" @tap="load">搜索</text></view
    ><view v-if="error" class="error"
      >{{ error }}<text class="link" @tap="load"> 重试</text></view
    ><view v-if="!full && stats" class="panel row between"
      ><view
        >知识条目 <text class="number">{{ stats.entity_count }}</text></view
      ><view
        >待审核 <text class="number">{{ stats.pending_count }}</text></view
      ></view
    ><view class="chips section"
      ><view
        v-for="item in kinds"
        :key="item"
        class="chip"
        :class="{ active: kind === (item === '全部' ? '' : item) }"
        @tap="filter(item)"
        >{{ item }}</view
      ></view
    ><view class="row between section"
      ><view class="title">知识条目</view
      ><text class="muted small">最近更新</text></view
    ><view v-if="busy" class="loading">正在读取知识条目…</view
    ><view
      v-for="item in visibleRows"
      :key="item.id"
      class="panel row"
      :class="{ 'entry-preview': !full }"
      @tap="go('entity-edit?id=' + item.id)"
      ><view class="icon-box"><AppIcon name="document" /></view
      ><view class="grow"
        ><view class="row between"
          ><text class="subtitle entry-name">{{ item.name }}</text
          ><text class="pill" :class="item.status">{{
            label(item.status)
          }}</text></view
        ><view class="tag">{{ item.kind }}</view
        ><view class="muted tiny entry-source">来源：{{ item.source_title }}</view
        ><view v-if="full" class="row between"
          ><text class="muted tiny">{{ dateText(item.updated_at, true) }}</text
          ><text v-if="item.is_demo" class="tiny green">示例资料</text></view
        ></view
      ><text class="chevron">›</text></view
    ><view v-if="!busy && !rows.length && !error" class="empty"
      >暂无知识条目，请先维护来源，再新增条目。</view
    >
    <view v-if="!full" class="actions knowledge-actions">
      <button class="primary" @tap="go('library' + query({ view: 'all', q, kind }))">查看完整文档</button>
      <button class="outline" @tap="go('sources')">文档管理</button>
    </view>
    <RoleNav v-if="!full" active="library" />
  </view>
</template>
<style scoped>
.knowledge-home .entry-preview { padding: 8rpx 22rpx; margin-bottom: 10rpx; }
.entry-preview .entry-name,
.entry-preview .entry-source {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.number {
  font-size: 43rpx;
  font-weight: 700;
  color: var(--primary);
  margin-left: 8rpx;
}
</style>
