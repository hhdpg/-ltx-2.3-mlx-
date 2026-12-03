<template>
  <el-drawer
    :model-value="modelValue"
    title="AI 优化提示词"
    direction="rtl"
    size="420px"
    class="ltx-prompt-drawer"
    :close-on-click-modal="!loading"
    @update:model-value="onClose"
  >
    <div class="drawer-body">
      <div class="meta-row">
        <span class="meta-chip">{{ modeLabel }}</span>
        <span class="meta-chip muted">{{ strengthLabel }}</span>
        <span v-if="config" class="meta-model">{{ config.model }}</span>
      </div>

      <div v-if="!config" class="state-text">正在读取配置…</div>
      <div v-else-if="!config.configured" class="state-box warn">
        未配置 <code>GLM_API_KEY</code>，请在 .env 中填写后重启后端。
      </div>
      <template v-else>
        <div class="source-preview">
          <div class="block-title">原始描述</div>
          <div class="source-text">{{ sourceText || "（空）" }}</div>
        </div>

        <div v-if="loading" class="state-box loading">
          <el-icon class="is-loading"><Loading /></el-icon>
          正在处理，免费接口偶尔需要几秒…
        </div>

        <div v-else-if="error" class="state-box error">{{ error }}</div>

        <template v-else-if="zhText">
          <div class="result-block">
            <div class="block-title">
              中文提示词（可修改后翻译）
              <span class="token-hint">{{ zhText.length }} 字符</span>
            </div>
            <el-input
              v-model="zhText"
              type="textarea"
              :rows="6"
              resize="vertical"
              placeholder="审核并修改中文提示词，确认后翻译成英文"
            />
            <div v-if="notes" class="notes">
              <div class="notes-title">改动说明</div>
              {{ notes }}
            </div>
            <div class="actions">
              <el-button type="primary" :loading="translating" @click="translateZh">
                {{ enText ? "重新翻译" : "翻译成英文" }}
              </el-button>
              <el-button :loading="loading" @click="run">重新优化</el-button>
            </div>
          </div>

          <div v-if="enText" class="result-block">
            <div class="block-title">
              英文提示词（用于 LTX）
              <span class="token-hint">{{ enText.length }} 字符</span>
            </div>
            <div class="result-text">{{ enText }}</div>
            <div class="actions">
              <el-button type="primary" @click="applyResult">替换到生成页</el-button>
              <el-button @click="copyResult">复制英文</el-button>
            </div>
          </div>
        </template>

        <div v-else class="actions">
          <el-button type="primary" :loading="loading" @click="run">开始优化</el-button>
        </div>
      </template>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { Loading } from "@element-plus/icons-vue";
import {
  fetchPromptConfig,
  optimizePrompt,
  translatePrompt,
  type OptimizeMode,
  type OptimizeStrength,
  type PromptConfig,
} from "@/api/prompt";
import { extractError } from "@/api/http";
import { useOptimizeHistory } from "@/utils/promptHistory";

const props = defineProps<{
  modelValue: boolean;
  sourceText: string;
  mode: OptimizeMode;
  strength: OptimizeStrength;
  styles: string[];
}>();

const emit = defineEmits<{
  (event: "update:modelValue", value: boolean): void;
  (event: "apply", value: string): void;
}>();

const MODE_LABELS: Record<OptimizeMode, string> = {
  t2v: "文生视频",
  i2v: "图生视频",
  extend: "视频续写",
  retake: "局部重拍",
};
const STRENGTH_LABELS: Record<OptimizeStrength, string> = {
  light: "轻改",
  standard: "标准",
  rich: "增强",
};

const modeLabel = computed(() => MODE_LABELS[props.mode] ?? props.mode);
const strengthLabel = computed(() => STRENGTH_LABELS[props.strength] ?? props.strength);

const history = useOptimizeHistory();
const config = ref<PromptConfig | null>(null);
const loading = ref(false);
const translating = ref(false);
const error = ref<string | null>(null);
const zhText = ref("");
const notes = ref("");
const enText = ref("");

function resetOutputs() {
  zhText.value = "";
  notes.value = "";
  enText.value = "";
  error.value = null;
}

async function loadConfig() {
  try {
    config.value = await fetchPromptConfig();
  } catch (err) {
    error.value = extractError(err).message;
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return;
    resetOutputs();
    void loadConfig();
  },
);

async function run() {
  if (!config.value?.configured) return;
  const text = props.sourceText.trim();
  if (!text) {
    error.value = "请先填写原始描述";
    return;
  }
  loading.value = true;
  resetOutputs();
  try {
    const data = await optimizePrompt({
      text,
      mode: props.mode,
      styles: props.styles,
      strength: props.strength,
      language: "zh",
    });
    zhText.value = data.optimized;
    notes.value = data.notes;
    history.add({
      source: text,
      optimized: data.optimized,
      notes: data.notes,
      mode: props.mode,
      strength: props.strength,
      styles: [...props.styles],
      language: "zh",
      model: data.model,
    });
  } catch (err) {
    error.value = extractError(err).message;
  } finally {
    loading.value = false;
  }
}

async function translateZh() {
  const text = zhText.value.trim();
  if (!text) {
    error.value = "中文提示词为空，无法翻译";
    return;
  }
  translating.value = true;
  error.value = null;
  try {
    const data = await translatePrompt(text);
    enText.value = data.optimized;
  } catch (err) {
    error.value = extractError(err).message;
  } finally {
    translating.value = false;
  }
}

function applyResult() {
  if (!enText.value) return;
  emit("apply", enText.value);
  emit("update:modelValue", false);
}

async function copyResult() {
  if (!enText.value) return;
  try {
    await navigator.clipboard.writeText(enText.value);
    ElMessage.success("已复制英文提示词");
  } catch {
    ElMessage.warning("复制失败，请手动选择文本");
  }
}

function onClose(value: boolean) {
  if (loading.value || translating.value) return;
  emit("update:modelValue", value);
}
</script>

<style>
/* el-drawer 会 teleport 到 body，scoped 样式作用不到内部结构 */
.el-drawer.ltx-prompt-drawer {
  background-color: #161b22;
}
.ltx-prompt-drawer .el-drawer__header {
  margin-bottom: 12px;
  color: #e6edf3;
}
.ltx-prompt-drawer .el-drawer__title {
  color: #e6edf3;
  font-size: 15px;
  font-weight: 600;
}
.ltx-prompt-drawer .el-drawer__close-btn {
  color: #9aa7b4;
}
.ltx-prompt-drawer .el-drawer__body {
  color: #e6edf3;
}
</style>

<style scoped>
.drawer-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.meta-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.meta-chip {
  font-size: 11px;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--accent-soft, #eef2ff);
  color: var(--accent, #4f46e5);
}
.meta-chip.muted {
  background: var(--bg-panel-soft);
  color: var(--text-dim);
}
.meta-model {
  margin-left: auto;
  font-size: 11px;
  color: var(--text-faint);
}
.lang-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.lang-label {
  font-size: 12px;
  color: var(--text-dim);
}
.lang-hint {
  font-size: 11px;
  color: var(--text-faint);
}
.warn-note {
  font-size: 11.5px;
  line-height: 1.7;
  color: #e0b341;
  background: rgba(210, 153, 34, 0.1);
  border-radius: 8px;
  padding: 8px 10px;
}
.result-block + .result-block {
  margin-top: 4px;
  padding-top: 12px;
  border-top: 1px dashed var(--border);
}
.block-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 6px;
}
.token-hint {
  font-weight: 400;
  font-size: 11px;
  color: var(--text-faint);
}
.source-preview {
  background: var(--bg-panel-soft);
  border-radius: 8px;
  padding: 10px;
}
.source-text {
  font-size: 12px;
  color: var(--text-dim);
  line-height: 1.6;
  max-height: 96px;
  overflow: auto;
  white-space: pre-wrap;
}
.state-text {
  font-size: 12px;
  color: var(--text-faint);
}
.state-box {
  font-size: 12px;
  border-radius: 8px;
  padding: 10px;
  line-height: 1.6;
  display: flex;
  align-items: center;
  gap: 6px;
}
.state-box.warn {
  background: rgba(210, 153, 34, 0.12);
  color: #e0b341;
}
.state-box.error {
  background: rgba(248, 81, 73, 0.12);
  color: var(--error, #f85149);
}
.state-box.loading {
  background: var(--bg-panel-soft);
  color: var(--text-dim);
}
.result-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.result-text {
  background: #0f172a;
  color: #d7e0ff;
  border-radius: 8px;
  padding: 11px;
  font-size: 12px;
  line-height: 1.7;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  max-height: 260px;
  overflow: auto;
  word-break: break-word;
  white-space: pre-wrap;
}
.notes {
  background: var(--bg-panel-soft);
  border-radius: 8px;
  padding: 9px;
  font-size: 11.5px;
  color: var(--text-dim);
  line-height: 1.7;
}
.notes-title {
  font-weight: 600;
  color: var(--text);
  margin-bottom: 3px;
}
.actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.meta-row .meta-chip.muted {
  color: #c9d3e0;
}
</style>
