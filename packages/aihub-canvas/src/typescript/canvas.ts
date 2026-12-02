/**
 * aihub-canvas —— SVG 标注画布引擎（占位）
 *
 * P3 阶段从 CVAT cvat-canvas 移植，保留完整的交互 Handler 体系：
 *   drawHandler / editHandler / mergeHandler / groupHandler / splitHandler /
 *   sliceHandler / interactionHandler / autoborderHandler / masksHandler /
 *   zoomHandler / regionSelector / objectSelector / crosshair
 * 依赖：svg.js 2.7 + svg.draw/drag/resize/select + martinez-polygon-clipping + polylabel
 */

export class Canvas {
  /** 占位：P3 移植 cvat-canvas 的 Canvas 入口 */
  constructor() {
    // noop
  }
}
