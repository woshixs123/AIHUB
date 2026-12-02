/**
 * aihub-core —— 前端核心数据层（占位）
 * P1/P2 阶段从 CVAT cvat-core 移植：server-proxy / 模型对象 / annotations / rle-utils 等
 */

export const AIHUB_CORE_VERSION = '0.1.0';

export interface ApiInfo {
  service: string;
  version: string;
  status: string;
  time: string;
}

/** 占位：API 客户端入口，P2 阶段实现 */
export async function fetchApiInfo(baseUrl = ''): Promise<ApiInfo> {
  const res = await fetch(`${baseUrl}/api/health`);
  if (!res.ok) {
    throw new Error(`health check failed: ${res.status}`);
  }
  return (await res.json()) as ApiInfo;
}
