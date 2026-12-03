<template>
  <div class="studio-page">
    <header class="page-head">
      <div>
        <h1>提示词工坊</h1>
        <p class="sub">一句话 → 中文提示词（可修改）→ 翻译成英文给 LTX</p>
      </div>
      <div class="head-meta">
        <span v-if="config" class="model-chip" :class="{ off: !config.configured }">
          {{ config.model }} · {{ config.configured ? "已就绪" : "未配置 Key" }}
        </span>
        <el-button size="small" text @click="loadConfig">刷新配置</el-button>
      </div>
    </header>

    <div v-if="config && !config.configured" class="banner">
      未检测到 <code>GLM_API_KEY</code>。在 <code>.env</code> 中填写后重启后端即可使用；
      提示词文本会发送给智谱 GLM，图片与视频不会离开本机。
    </div>

    <div class="grid">
      <!-- 左：输入 -->
      <section class="card">
        <div class="card-title">你的原始描述</div>
        <el-input
          v-model="source"
          type="textarea"
          :rows="7"
          :maxlength="config?.max_input_length ?? 2000"
          show-word-limit
          resize="vertical"
          placeholder="用中文或英文随便写，口语也可以，例如：一个女人在雨夜走进便利店，镜头跟着她，然后她停下来看向货架"
        />

        <div class="field">
          <span class="field-label">用途</span>
          <div class="chips">
            <button
              v-for="mode in modeOptions"
              :key="mode.value"
              type="button"
              class="chip"
              :class="{ active: currentMode === mode.value }"
              @click="currentMode = mode.value"
            >
              {{ mode.label }}
            </button>
          </div>
        </div>

        <div class="field">
          <span class="field-label">风格</span>
          <div class="chips">
            <button
              v-for="style in styleOptions"
              :key="style.value"
              type="button"
              class="chip"
              :class="{ active: currentStyles.includes(style.value) }"
              @click="toggleStyle(style.value)"
            >
              {{ style.label }}
            </button>
          </div>
        </div>

        <div class="field horizontal">
          <span class="field-label">强度</span>
          <el-radio-group v-model="currentStrength" size="small">
            <el-radio-button value="light">轻改</el-radio-button>
            <el-radio-button value="standard">标准</el-radio-button>
            <el-radio-button value="rich">增强</el-radio-button>
          </el-radio-group>
        </div>

        <div class="actions">
          <el-button
            type="primary"
            :loading="loading"
            :disabled="!canRun"
            @click="run"
          >
            优化
          </el-button>
          <span class="hint">{{ source.trim().length }} / {{ config?.max_input_length ?? 2000 }}</span>
        </div>
        <div v-if="error" class="error-text">{{ error }}</div>
      </section>

      <!-- 右：结果 -->
      <section class="card">
        <div class="card-title">
          中文提示词（可修改）
          <span v-if="zhText" class="char-count">{{ zhText.length }} 字符</span>
        </div>

        <div v-if="loading" class="placeholder">
          <el-icon class="is-loading"><Loading /></el-icon>
          正在优化，免费接口偶尔需要几秒…
        </div>
        <template v-else-if="zhText">
          <el-input
            v-model="zhText"
            type="textarea"
            :rows="7"
            resize="vertical"
            placeholder="审核并修改中文提示词，确认后翻译成英文"
          />
          <div v-if="notes" class="notes">
            <div class="notes-title">改动说明</div>
            {{ notes }}
          </div>
          <div class="result-actions">
            <el-button type="primary" :loading="translating" @click="translateZh">
              {{ enText ? "重新翻译" : "翻译成英文" }}
            </el-button>
            <el-button :loading="loading" :disabled="!canRun" @click="run">重新优化</el-button>
          </div>
        </template>
        <div v-else class="placeholder muted">填写左侧描述后点击「优化」</div>

        <template v-if="enText">
          <div class="card-title english-title">
            英文提示词（用于 LTX）
            <span class="char-count">{{ enText.length }} 字符</span>
          </div>
          <pre class="result-text">{{ enText }}</pre>
          <div class="result-actions">
            <el-button type="primary" @click="useInGenerate">用到生成页</el-button>
            <el-button @click="copyResult">复制英文</el-button>
          </div>
        </template>
      </section>
    </div>

    <!-- 最近优化 -->
    <section class="card history">
      <div class="card-title">
        最近优化
        <el-button v-if="history.items.value.length" size="small" text @click="history.clear()">
          清空
        </el-button>
      </div>
      <div v-if="!history.items.value.length" class="placeholder muted">暂无记录（仅保存在本机浏览器）</div>
      <ul v-else class="history-list">
        <li v-for="item in history.items.value" :key="item.id" class="history-item">
          <div class="history-main">
            <span class="history-source">{{ item.source }}</span>
            <span class="history-time">{{ formatTime(item.createdAt) }}</span>
          </div>
          <div class="history-opt">{{ item.optimized }}</div>
          <div class="history-actions">
            <button type="button" class="link" @click="restore(item)">载入</button>
            <button type="button" class="link" @click="copyText(item.optimized)">复制</button>
            <button type="button" class="link danger" @click="history.remove(item.id)">删除</button>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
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
import { useOptimizeHistory, type OptimizeHistoryItem } from "@/utils/promptHistory";
import { useGenerationStore } from "@/stores/generation";

const router = useRouter();
const generation = useGenerationStore();
const history = useOptimizeHistory();

const config = ref<PromptConfig | null>(null);
const source = ref("");
const currentMode = ref<OptimizeMode>("t2v");
const currentStrength = ref<OptimizeStrength>("standard");
const currentStyles = ref<string[]>(["cinematic"]);
const loading = ref(false);
const translating = ref(false);
const error = ref<string | null>(null);
const zhText = ref("");
const notes = ref("");
const enText = ref("");

const modeOptions: { value: OptimizeMode; label: string }[] = [
  { value: "t2v", label: "文生视频" },
  { value: "i2v", label: "图生视频" },
  { value: "extend", label: "续写" },
  { value: "retake", label: "局部重拍" },
];

const styleOptions = [
  { value: "cinematic", label: "电影感" },
  { value: "documentary", label: "纪实" },
  { value: "animation", label: "动画" },
  { value: "commercial", label: "产品广告" },
  { value: "anime", label: "日式动画" },
  { value: "realistic", label: "写实" },
];

const canRun = computed(
  () => Boolean(config.value?.configured) && source.value.trim().length > 0 && !loading.value,
);

async function loadConfig() {
  try {
    config.value = await fetchPromptConfig();
  } catch (err) {
    error.value = extractError(err).message;
  }
}

function toggleStyle(value: string) {
  const index = currentStyles.value.indexOf(value);
  if (index >= 0) {
    currentStyles.value.splice(index, 1);
  } else {
    currentStyles.value.push(value);
  }
}

async function run() {
  const text = source.value.trim();
  if (!text) {
    error.value = "请先填写原始描述";
    return;
  }
  loading.value = true;
  error.value = null;
  zhText.value = "";
  notes.value = "";
  enText.value = "";
  try {
    const data = await optimizePrompt({
      text,
      mode: currentMode.value,
      styles: [...currentStyles.value],
      strength: currentStrength.value,
      language: "zh",
    });
    zhText.value = data.optimized;
    notes.value = data.notes;
    history.add({
      source: text,
      optimized: data.optimized,
      notes: data.notes,
      mode: currentMode.value,
      strength: currentStrength.value,
      styles: [...currentStyles.value],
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

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success("已复制");
  } catch {
    ElMessage.warning("复制失败，请手动选择文本");
  }
}

function copyResult() {
  if (enText.value) void copyText(enText.value);
}

function useInGenerate() {
  if (!enText.value) return;
  generation.prompt = enText.value;
  if (currentMode.value === "i2v") generation.setTaskType("I2V");
  else if (currentMode.value === "t2v") generation.setTaskType("T2V");
  router.push("/generate");
  ElMessage.success("已填入生成页提示词");
}

function restore(item: OptimizeHistoryItem) {
  source.value = item.source;
  currentMode.value = item.mode;
  currentStrength.value = item.strength;
  currentStyles.value = [...item.styles];
  zhText.value = item.optimized;
  notes.value = item.notes;
  enText.value = "";
  error.value = null;
}

function formatTime(ts: number): string {
  const diff = Date.now() - ts;
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  return new Date(ts).toLocaleDateString();
}

onMounted(loadConfig);
</script>

<style scoped>
.studio-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}
.page-head h1 {
  margin: 0;
  font-size: 20px;
}
.sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--text-dim);
}
.head-meta {
  display: flex;
  align-items: center;
  gap: 8px;
}
.model-chip {
  font-size: 11px;
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
}
.model-chip.off {
  background: rgba(210, 153, 34, 0.14);
  color: #e0b341;
}
.banner {
  font-size: 12px;
  line-height: 1.7;
  padding: 10px 12px;
  border-radius: var(--radius);
  background: rgba(210, 153, 34, 0.1);
  border: 1px solid rgba(210, 153, 34, 0.3);
  color: #e0b341;
}
.grid {
  display: grid;
  grid-template-columns: 1fr 1.1fr;
  gap: 12px;
}
@media (max-width: 980px) {
  .grid {
    grid-template-columns: 1fr;
  }
}
.card {
  background: var(--bg-panel);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.card-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  font-weight: 600;
}
.char-count {
  font-size: 11px;
  font-weight: 400;
  color: var(--text-faint);
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.field.horizontal {
  flex-direction: row;
  align-items: center;
  gap: 10px;
}
.field-label {
  font-size: 12px;
  color: var(--text-dim);
}
.field-hint {
  font-size: 11px;
  color: var(--text-faint);
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.chip {
  font-size: 12px;
  padding: 4px 11px;
  border-radius: 999px;
  background: var(--bg-panel-soft);
  border: 1px solid var(--border);
  color: var(--text-dim);
  cursor: pointer;
  transition: all 0.15s;
}
.chip:hover {
  color: var(--accent);
  border-color: var(--accent);
}
.chip.active {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent);
}
.actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.hint {
  font-size: 11px;
  color: var(--text-faint);
  font-variant-numeric: tabular-nums;
}
.error-text {
  font-size: 12px;
  color: var(--error);
}
.placeholder {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 180px;
  font-size: 12px;
  color: var(--text-dim);
  border: 1px dashed var(--border);
  border-radius: 8px;
}
.placeholder.muted {
  color: var(--text-faint);
}
.result-area {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.result-text {
  margin: 0;
  background: #0a0f17;
  border: 1px solid var(--border);
  color: #cfe0ff;
  border-radius: 8px;
  padding: 12px;
  font-size: 12.5px;
  line-height: 1.7;
  font-family: var(--mono);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 300px;
  overflow: auto;
}
.notes {
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--text-dim);
  background: var(--bg-panel-soft);
  border-radius: 8px;
  padding: 9px 10px;
}
.notes-title {
  font-weight: 600;
  color: var(--text);
  margin-bottom: 3px;
}
.result-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.history-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}
.history-item {
  padding: 9px 0;
  border-bottom: 1px dashed var(--border);
}
.history-item:last-child {
  border-bottom: none;
}
.history-main {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
}
.history-source {
  color: var(--text-dim);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.history-time {
  color: var(--text-faint);
  flex-shrink: 0;
}
.history-opt {
  font-size: 11.5px;
  color: var(--text-faint);
  font-family: var(--mono);
  margin: 3px 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.history-actions {
  display: flex;
  gap: 10px;
}
.link {
  background: none;
  border: none;
  padding: 0;
  font-size: 11.5px;
  color: var(--accent);
  cursor: pointer;
}
.link.danger {
  color: var(--error);
}
</style>
