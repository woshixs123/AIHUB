/**
 * 演示用帧生成器（仅开发环境）。
 *
 * 标注页依赖 `GET /api/jobs/:id/data?type=chunk&index=0` 返回一个 zip，
 * 里面按顺序打包若干张图片。为了在不启动真实后端（依赖 PostgreSQL）的情况下
 * 把标注工作台跑起来，这里用纯 Node 生成 PNG 图片 + zip（store 模式，不压缩）。
 *
 * 不引入任何第三方依赖：PNG 手写 chunk，zip 手写 local file header / 中央目录。
 */

import { deflateSync } from 'node:zlib';

export const FRAME_WIDTH = 640;
export const FRAME_HEIGHT = 480;

// ---------------------------------------------------------------------------
// PNG 编码
// ---------------------------------------------------------------------------

const CRC_TABLE = (() => {
    const table = new Int32Array(256);
    for (let n = 0; n < 256; n += 1) {
        let c = n;
        for (let k = 0; k < 8; k += 1) {
            c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
        }
        table[n] = c;
    }
    return table;
})();

function crc32(buffer: Buffer): number {
    let c = -1;
    for (let i = 0; i < buffer.length; i += 1) {
        c = CRC_TABLE[(c ^ buffer[i]) & 0xff] ^ (c >>> 8);
    }
    return (c ^ -1) >>> 0;
}

function pngChunk(type: string, data: Buffer): Buffer {
    const length = Buffer.alloc(4);
    length.writeUInt32BE(data.length, 0);
    const typeBuffer = Buffer.from(type, 'ascii');
    const crc = Buffer.alloc(4);
    crc.writeUInt32BE(crc32(Buffer.concat([typeBuffer, data])), 0);
    return Buffer.concat([length, typeBuffer, data, crc]);
}

function encodePNG(width: number, height: number, rgba: Buffer): Buffer {
    const signature = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
    const ihdr = Buffer.alloc(13);
    ihdr.writeUInt32BE(width, 0);
    ihdr.writeUInt32BE(height, 4);
    ihdr[8] = 8; // bit depth
    ihdr[9] = 6; // color type: RGBA
    ihdr[10] = 0;
    ihdr[11] = 0;
    ihdr[12] = 0;

    const stride = width * 4 + 1;
    const raw = Buffer.alloc(stride * height);
    for (let y = 0; y < height; y += 1) {
        raw[y * stride] = 0; // filter type: none
        rgba.copy(raw, y * stride + 1, y * width * 4, (y + 1) * width * 4);
    }

    const idat = deflateSync(raw, { level: 6 });
    return Buffer.concat([
        signature,
        pngChunk('IHDR', ihdr),
        pngChunk('IDAT', idat),
        pngChunk('IEND', Buffer.alloc(0)),
    ]);
}

// ---------------------------------------------------------------------------
// 极简绘图
// ---------------------------------------------------------------------------

class Canvas {
    public readonly pixels: Buffer;
    public readonly width: number;
    public readonly height: number;

    public constructor(width: number, height: number) {
        this.width = width;
        this.height = height;
        this.pixels = Buffer.alloc(width * height * 4);
    }

    public blend(x: number, y: number, r: number, g: number, b: number, alpha: number): void {
        if (x < 0 || y < 0 || x >= this.width || y >= this.height) return;
        const offset = (y * this.width + x) * 4;
        const a = Math.max(0, Math.min(1, alpha));
        this.pixels[offset] = Math.round(this.pixels[offset] * (1 - a) + r * a);
        this.pixels[offset + 1] = Math.round(this.pixels[offset + 1] * (1 - a) + g * a);
        this.pixels[offset + 2] = Math.round(this.pixels[offset + 2] * (1 - a) + b * a);
        this.pixels[offset + 3] = 255;
    }

    public fillRect(x0: number, y0: number, x1: number, y1: number, rgb: [number, number, number], alpha = 1): void {
        for (let y = Math.max(0, y0); y < Math.min(this.height, y1); y += 1) {
            for (let x = Math.max(0, x0); x < Math.min(this.width, x1); x += 1) {
                this.blend(x, y, rgb[0], rgb[1], rgb[2], alpha);
            }
        }
    }

    public fillCircle(cx: number, cy: number, radius: number, rgb: [number, number, number], alpha = 1): void {
        const r2 = radius * radius;
        for (let y = Math.floor(cy - radius); y <= cy + radius; y += 1) {
            for (let x = Math.floor(cx - radius); x <= cx + radius; x += 1) {
                const dx = x - cx;
                const dy = y - cy;
                if (dx * dx + dy * dy <= r2) this.blend(x, y, rgb[0], rgb[1], rgb[2], alpha);
            }
        }
    }

    public strokeRect(x0: number, y0: number, x1: number, y1: number, rgb: [number, number, number], width = 2): void {
        this.fillRect(x0, y0, x1, y0 + width, rgb);
        this.fillRect(x0, y1 - width, x1, y1, rgb);
        this.fillRect(x0, y0, x0 + width, y1, rgb);
        this.fillRect(x1 - width, y0, x1, y1, rgb);
    }
}

// 5x7 点阵，仅数字 + 少量字母
const GLYPHS: Record<string, string[]> = {
    '0': ['01110', '10001', '10011', '10101', '11001', '10001', '01110'],
    '1': ['00100', '01100', '00100', '00100', '00100', '00100', '01110'],
    '2': ['01110', '10001', '00001', '00110', '01000', '10000', '11111'],
    '3': ['11110', '00001', '00001', '01110', '00001', '00001', '11110'],
    '4': ['00010', '00110', '01010', '10010', '11111', '00010', '00010'],
    '5': ['11111', '10000', '11110', '00001', '00001', '10001', '01110'],
    '6': ['00110', '01000', '10000', '11110', '10001', '10001', '01110'],
    '7': ['11111', '00001', '00010', '00100', '01000', '01000', '01000'],
    '8': ['01110', '10001', '10001', '01110', '10001', '10001', '01110'],
    '9': ['01110', '10001', '10001', '01111', '00001', '00010', '01100'],
    F: ['11111', '10000', '10000', '11110', '10000', '10000', '10000'],
    R: ['11110', '10001', '10001', '11110', '10100', '10010', '10001'],
    A: ['01110', '10001', '10001', '11111', '10001', '10001', '10001'],
    M: ['10001', '11011', '10101', '10101', '10001', '10001', '10001'],
    E: ['11111', '10000', '10000', '11110', '10000', '10000', '11111'],
    I: ['01110', '00100', '00100', '00100', '00100', '00100', '01110'],
    H: ['10001', '10001', '10001', '11111', '10001', '10001', '10001'],
    U: ['10001', '10001', '10001', '10001', '10001', '10001', '01110'],
    B: ['11110', '10001', '10001', '11110', '10001', '10001', '11110'],
    D: ['11110', '10001', '10001', '10001', '10001', '10001', '11110'],
    O: ['01110', '10001', '10001', '10001', '10001', '10001', '01110'],
    ' ': ['00000', '00000', '00000', '00000', '00000', '00000', '00000'],
};

function drawText(canvas: Canvas, text: string, x0: number, y0: number, scale: number, rgb: [number, number, number]): void {
    let cursor = x0;
    for (const char of text.toUpperCase()) {
        const glyph = GLYPHS[char];
        if (glyph) {
            glyph.forEach((row, ry) => {
                [...row].forEach((bit, rx) => {
                    if (bit === '1') {
                        canvas.fillRect(
                            cursor + rx * scale,
                            y0 + ry * scale,
                            cursor + (rx + 1) * scale,
                            y0 + (ry + 1) * scale,
                            rgb,
                        );
                    }
                });
            });
        }
        cursor += 6 * scale;
    }
}

// ---------------------------------------------------------------------------
// 造一张"像照片"的测试帧
// ---------------------------------------------------------------------------

function renderFrame(index: number): Buffer {
    const canvas = new Canvas(FRAME_WIDTH, FRAME_HEIGHT);

    // 背景渐变
    for (let y = 0; y < FRAME_HEIGHT; y += 1) {
        const t = y / FRAME_HEIGHT;
        const r = Math.round(28 + t * 42);
        const g = Math.round(38 + t * 46);
        const b = Math.round(52 + t * 40);
        canvas.fillRect(0, y, FRAME_WIDTH, y + 1, [r, g, b]);
    }

    // 地面网格，方便画框时判断比例
    for (let x = 0; x < FRAME_WIDTH; x += 50) {
        canvas.fillRect(x, 0, x + 1, FRAME_HEIGHT, [255, 255, 255], 0.06);
    }
    for (let y = 0; y < FRAME_HEIGHT; y += 50) {
        canvas.fillRect(0, y, FRAME_WIDTH, y + 1, [255, 255, 255], 0.06);
    }

    // 中景"车道"
    canvas.fillRect(0, 344, FRAME_WIDTH, FRAME_HEIGHT, [40, 52, 68], 0.9);
    for (let x = 32; x < FRAME_WIDTH; x += 96) {
        canvas.fillRect(x, 432, x + 56, 438, [220, 220, 220], 0.55);
    }

    // 运动目标：一个随帧移动的"车"
    const carX = 70 + (index % 6) * 78;
    const carY = 230 + Math.round(Math.sin(index / 2) * 20);
    canvas.fillRect(carX, carY, carX + 150, carY + 100, [255, 138, 76], 0.95);
    canvas.fillRect(carX + 14, carY + 14, carX + 136, carY + 64, [28, 32, 40], 0.85);
    canvas.fillCircle(carX + 36, carY + 100, 17, [24, 24, 28]);
    canvas.fillCircle(carX + 116, carY + 100, 17, [24, 24, 28]);

    // 另一个目标：行人
    const px = 480 - (index % 5) * 20;
    canvas.fillCircle(px, 150, 14, [102, 186, 255]);
    canvas.fillRect(px - 13, 164, px + 13, 250, [60, 138, 220], 0.95);

    // 帧号
    const label = `FRAME ${String(index).padStart(2, '0')}`;
    drawText(canvas, label, 22, 18, 4, [255, 255, 255]);
    drawText(canvas, 'AIHUB DEMO', 22, 404, 2, [255, 255, 255]);

    return encodePNG(FRAME_WIDTH, FRAME_HEIGHT, canvas.pixels);
}

let cachedFrames: Buffer[] | null = null;

export function demoFrames(count: number): Buffer[] {
    if (!cachedFrames || cachedFrames.length !== count) {
        cachedFrames = Array.from({ length: count }, (_, i) => renderFrame(i));
    }
    return cachedFrames;
}

// ---------------------------------------------------------------------------
// zip（store，不压缩）
// ---------------------------------------------------------------------------

function makeZip(files: { name: string; data: Buffer }[]): Buffer {
    const locals: Buffer[] = [];
    const centrals: Buffer[] = [];
    let offset = 0;

    files.forEach((file) => {
        const nameBuffer = Buffer.from(file.name, 'utf8');
        const crc = crc32(file.data);

        const local = Buffer.alloc(30);
        local.writeUInt32LE(0x04034b50, 0);
        local.writeUInt16LE(20, 4);
        local.writeUInt16LE(0, 6);
        local.writeUInt16LE(0, 8); // method: store
        local.writeUInt16LE(0, 10);
        local.writeUInt16LE(0x21, 12);
        local.writeUInt32LE(crc, 14);
        local.writeUInt32LE(file.data.length, 18);
        local.writeUInt32LE(file.data.length, 22);
        local.writeUInt16LE(nameBuffer.length, 26);
        local.writeUInt16LE(0, 28);

        locals.push(local, nameBuffer, file.data);

        const central = Buffer.alloc(46);
        central.writeUInt32LE(0x02014b50, 0);
        central.writeUInt16LE(20, 4);
        central.writeUInt16LE(20, 6);
        central.writeUInt16LE(0, 8);
        central.writeUInt16LE(0, 10);
        central.writeUInt16LE(0, 12);
        central.writeUInt16LE(0x21, 14);
        central.writeUInt32LE(crc, 16);
        central.writeUInt32LE(file.data.length, 20);
        central.writeUInt32LE(file.data.length, 24);
        central.writeUInt16LE(nameBuffer.length, 28);
        central.writeUInt16LE(0, 30);
        central.writeUInt16LE(0, 32);
        central.writeUInt16LE(0, 34);
        central.writeUInt16LE(0, 36);
        central.writeUInt32LE(0, 38);
        central.writeUInt32LE(offset, 42);
        centrals.push(central, nameBuffer);

        offset += local.length + nameBuffer.length + file.data.length;
    });

    const centralSize = centrals.reduce((sum, b) => sum + b.length, 0);
    const eocd = Buffer.alloc(22);
    eocd.writeUInt32LE(0x06054b50, 0);
    eocd.writeUInt16LE(0, 4);
    eocd.writeUInt16LE(0, 6);
    eocd.writeUInt16LE(files.length, 8);
    eocd.writeUInt16LE(files.length, 10);
    eocd.writeUInt32LE(centralSize, 12);
    eocd.writeUInt32LE(offset, 16);
    eocd.writeUInt16LE(0, 20);

    return Buffer.concat([...locals, ...centrals, eocd]);
}

export function demoChunk(frames: Buffer[], startFrame: number, count: number): Buffer {
    const files = frames.slice(startFrame, startFrame + count).map((data, i) => ({
        name: `${String(startFrame + i).padStart(6, '0')}.png`,
        data,
    }));
    return makeZip(files);
}
