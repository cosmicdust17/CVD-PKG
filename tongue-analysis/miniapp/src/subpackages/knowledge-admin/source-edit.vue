<script setup lang="ts">
import { ref } from "vue";
import { onShow, onLoad } from "@dcloudio/uni-app";
import { api, upload, toastError } from "@/utils/request";
import type { Source } from "@/types";
import { requireAuth } from "@/stores/auth";
// #ifdef MP-WEIXIN
declare const wx: { chooseMessageFile: typeof uni.chooseMessageFile };
// #endif
const id = ref(""),
  title = ref(""),
  citation = ref(""),
  isDemo = ref(false),
  fileId = ref(""),
  fileName = ref(""),
  fileSize = ref<number | null>(null),
  busy = ref(false);
const maxDocumentSize = 10 * 1024 * 1024;
function sizeText(size: number) {
  if (size >= 1024 * 1024) return (size / (1024 * 1024)).toFixed(2) + " MB";
  if (size >= 1024) return (size / 1024).toFixed(1) + " KB";
  return size + " B";
}
onShow(() => requireAuth("knowledge_admin"));
onLoad(async (opts) => {
  id.value = opts?.id || "";
  if (!id.value || !requireAuth("knowledge_admin")) return;
  try {
    const s = (await api<{ items: Source[] }>("/knowledge/sources")).items.find(
      (x) => x.id === id.value,
    );
    if (!s) throw new Error("来源不存在");
    title.value = s.title;
    citation.value = s.citation;
    isDemo.value = s.is_demo;
    fileId.value = s.file_id || "";
    fileName.value = s.file_name || "";
    fileSize.value = s.file_size ?? null;
  } catch (e) {
    toastError(e);
  }
});
async function uploadDocument(file: { path: string; name: string; size: number }) {
  if (!/\.(pdf|txt)$/i.test(file.name)) {
    uni.showToast({ title: "请选择 PDF 或 TXT 文件", icon: "none" });
    return;
  }
  if (!file.size || file.size > maxDocumentSize) {
    uni.showToast({ title: file.size ? "文件不能超过10 MB" : "请选择非空文件", icon: "none" });
    return;
  }
  busy.value = true;
  try {
    const out = await upload(file.path, "document");
    fileId.value = out.id;
    fileName.value = out.name;
    fileSize.value = out.size;
    if (!title.value) title.value = out.name;
  } catch (e) {
    toastError(e);
  } finally {
    busy.value = false;
  }
}
function choose() {
  // #ifdef MP-WEIXIN
  wx.chooseMessageFile({
    count: 1,
    type: "file",
    extension: ["pdf", "txt"],
    success: (r) => { if (r.tempFiles[0]) void uploadDocument(r.tempFiles[0]); },
    fail: () => {},
  });
  // #endif
  // #ifdef H5
  uni.chooseFile({
    count: 1,
    type: "all",
    extension: [".pdf", ".txt"],
    success: (r) => {
      const files = Array.isArray(r.tempFiles) ? r.tempFiles : [r.tempFiles];
      const file = files[0] as File & { path: string };
      if (file) void uploadDocument(file);
    },
    fail: () => {},
  });
  // #endif
}
function demoChange(event: unknown) {
  isDemo.value = (event as { detail: { value: boolean } }).detail.value;
}
async function save() {
  busy.value = true;
  try {
    await api(
      "/knowledge/sources" + (id.value ? "/" + id.value : ""),
      id.value ? "PUT" : "POST",
      {
        title: title.value,
        citation: citation.value,
        file_id: fileId.value || null,
        is_demo: isDemo.value,
      },
    );
    uni.showToast({ title: "来源已保存", icon: "success" });
    uni.navigateBack();
  } catch (e) {
    toastError(e);
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <view class="page"
    ><view class="panel"
      ><view class="title">{{ id ? "编辑知识来源" : "新增知识来源" }}</view
      ><view class="muted small spaced"
        >保存原始文档与出处，实体和关系需另行整理维护。</view
      ><text class="label">来源标题</text
      ><view class="field"
        ><input
          v-model="title"
          maxlength="200"
          placeholder="文献、教材或资料名称" /></view
      ><text class="label">可追溯出处</text
      ><view class="field-area">
        <textarea
          v-model="citation"
          maxlength="3000"
          placeholder="作者、年份、章节或页码、URL等实际来源信息"
        /></view
      ><text class="label">原始文档（可选）</text
      ><button class="outline spaced" :disabled="busy" :loading="busy" @tap="choose">
        <!-- #ifdef MP-WEIXIN -->
        从微信会话选择
        <!-- #endif -->
        <!-- #ifdef H5 -->
        从本地选择
        <!-- #endif -->
      </button>
      <view v-if="fileName" class="row between selected-file">
        <text class="grow">{{ fileName }}</text>
        <text v-if="fileSize !== null" class="muted small">{{ sizeText(fileSize) }}</text>
      </view>
      <view class="form-hint"
        >支持 PDF 和 UTF-8 TXT，最大 10 MB。原文保存后由独立入库流程处理向量和图谱。</view
      ><view class="row between spaced"
        ><text>标记为联调示例资料</text
        ><switch :checked="isDemo" color="#087f56" @change="demoChange" /></view
      ><button
        class="primary spaced"
        :loading="busy"
        :disabled="busy"
        @tap="save"
      >
        保存来源
      </button></view
    ></view
  >
</template>
<style scoped>
.selected-file {
  margin-top: 12rpx;
  padding: 14rpx 18rpx;
  border-radius: 12rpx;
  background: var(--tint);
}
.selected-file .grow { overflow-wrap: anywhere; }
</style>
