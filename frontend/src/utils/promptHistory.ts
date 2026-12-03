import { ref } from "vue";
import type { OptimizeLanguage, OptimizeMode, OptimizeStrength } from "@/api/prompt";

export interface OptimizeHistoryItem {
  id: string;
  source: string;
  optimized: string;
  notes: string;
  mode: OptimizeMode;
  strength: OptimizeStrength;
  styles: string[];
  language?: OptimizeLanguage;
  model: string;
  createdAt: number;
}

const STORAGE_KEY = "ltx.prompt.history.v1";
const MAX_ITEMS = 20;

function read(): OptimizeHistoryItem[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is OptimizeHistoryItem => {
        return (
          item &&
          typeof item === "object" &&
          typeof item.optimized === "string" &&
          typeof item.createdAt === "number"
        );
      })
      .slice(0, MAX_ITEMS);
  } catch {
    return [];
  }
}

const items = ref<OptimizeHistoryItem[]>(read());

function persist(): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(items.value));
  } catch {
    // 配额满或隐私模式：忽略，不影响主流程
  }
}

function add(item: Omit<OptimizeHistoryItem, "id" | "createdAt">): void {
  const entry: OptimizeHistoryItem = {
    ...item,
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    createdAt: Date.now(),
  };
  items.value = [entry, ...items.value].slice(0, MAX_ITEMS);
  persist();
}

function remove(id: string): void {
  items.value = items.value.filter((item) => item.id !== id);
  persist();
}

function clear(): void {
  items.value = [];
  persist();
}

export function useOptimizeHistory() {
  return { items, add, remove, clear };
}
