import { http } from "./http";

export type OptimizeMode = "t2v" | "i2v" | "extend" | "retake";
export type OptimizeStrength = "light" | "standard" | "rich";
export type OptimizeLanguage = "zh" | "en";

export interface PromptConfig {
  configured: boolean;
  model: string;
  max_input_length: number;
  max_prompt_length: number;
  modes: OptimizeMode[];
  strengths: OptimizeStrength[];
  styles: string[];
  languages: OptimizeLanguage[];
}

export interface OptimizePayload {
  text: string;
  mode: OptimizeMode;
  styles: string[];
  strength: OptimizeStrength;
  language: OptimizeLanguage;
}

export interface OptimizeResult {
  optimized: string;
  notes: string;
  tokens: number | null;
  model: string;
}

export async function fetchPromptConfig(): Promise<PromptConfig> {
  const { data } = await http.get<PromptConfig>("/prompt/config", {
    timeout: 10_000,
  });
  return data;
}

export async function optimizePrompt(
  payload: OptimizePayload,
): Promise<OptimizeResult> {
  const { data } = await http.post<OptimizeResult>("/prompt/optimize", payload, {
    timeout: 90_000,
  });
  return data;
}

/** 把用户审核后的中文提示词忠实翻译成英文。 */
export async function translatePrompt(text: string): Promise<OptimizeResult> {
  const { data } = await http.post<OptimizeResult>(
    "/prompt/translate",
    { text },
    { timeout: 90_000 },
  );
  return data;
}
