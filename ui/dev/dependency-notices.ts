import fs from 'node:fs';
import path from 'node:path';
import type { OutputBundle } from 'rollup';
import type { Plugin } from 'vite';

// Workers have separate Rollup builds. Collect their packages before the main build writes the index.
export function dependencyNotices() {
    const packages = new Set<string>();
    const collect = (bundle: OutputBundle): void => {
        for (const chunk of Object.values(bundle)) {
            if (chunk.type !== 'chunk') continue;
            for (const id of Object.keys(chunk.modules)) {
                const file = id.replace(/^\0/, '').replaceAll('\\', '/');
                const match = file.match(/^(.*\/node_modules\/(?:@[^/]+\/)?[^/]+)\//);
                if (match && path.isAbsolute(match[1])) packages.add(match[1]);
            }
        }
    };

    const main: Plugin = {
        name: 'aihub-dependency-notices',
        apply: 'build',
        buildStart() { packages.clear(); },
        generateBundle(_, bundle) {
            collect(bundle);
            const notices = new Map<string, string>();
            const index = new Set<string>();
            const add = (text: string): string => {
                const content = text.replace(/\r\n/g, '\n').trim() + '\n';
                if (!notices.has(content)) {
                    const name = 'notice-' + (notices.size + 1) + '.txt';
                    notices.set(content, name);
                    this.emitFile({ type: 'asset', fileName: 'license/' + name, source: content });
                }
                return notices.get(content)!;
            };

            const terms = new Map<string, string>();
            const missing: { label: string; license: string; credit: string }[] = [];
            for (const dir of [...packages].sort()) {
                const read = (name: string) => fs.readFileSync(path.join(dir, name), 'utf8');
                const meta = JSON.parse(read('package.json'));
                const label = [meta.name, meta.version, meta.license].join(' ');
                const files = fs.readdirSync(dir, { withFileTypes: true })
                    .filter((item) => item.isFile()).map((item) => item.name).sort();
                const copies = files.filter((name) => /^(licen[cs]e|notice|copying|copyright)([.-].*)?$/i.test(name))
                    .map((name) => read(name));
                const readme = files.find((name) => /^readme(\.md)?$/i.test(name));
                const info = !copies.length && readme ? read(readme) : '';
                const embedded = info.match(/(?:^|\n)((?:Copyright[^\n]*\n\s*)?Permission is hereby granted, free of charge,[\s\S]*?OTHER\s+DEALINGS\s+IN\s+THE\s+SOFTWARE\.)/i);
                if (!copies.length && embedded) copies.push(embedded[1]);
                if (!copies.length) {
                    // Metadata is attribution, not a substitute for a package-specific copyright notice.
                    const credit = info.match(/^.*©.*$/m)?.[0] || meta.author?.name ||
                        (typeof meta.author === 'string' ? meta.author : meta.homepage || '');
                    missing.push({ label, license: meta.license, credit });
                    continue;
                }

                for (const text of copies) {
                    const plain = text.trim().replace(/\s+/g, ' ');
                    if (plain.startsWith('Apache License Version 2.0, January 2004') &&
                        plain.includes('END OF TERMS AND CONDITIONS')) terms.set('Apache-2.0', text);
                    if (meta.license === 'MIT' && !terms.has('MIT')) {
                        const mit = text.match(/Permission is hereby granted,[\s\S]*?OTHER\s+DEALINGS\s+IN\s+THE\s+SOFTWARE\./i);
                        if (mit) terms.set('MIT', mit[0]);
                    }
                    if (meta.license === 'ISC' && !terms.has('ISC')) {
                        const isc = text.match(/Permission\s+to\s+use,\s+copy,\s+modify,[\s\S]*?PERFORMANCE\s+OF\s+THIS\s+SOFTWARE\./i);
                        if (isc) terms.set('ISC', isc[0]);
                    }
                }
                index.add([label, ...copies.map(add)].join(' '));
            }
            // OpenCV.js is copied from public/assets and never appears in Rollup's module graph.
            missing.push({ label: 'OpenCV.js 4.8.0 Apache-2.0', license: 'Apache-2.0', credit: 'OpenCV' });
            for (const { label, license, credit } of missing) {
                const text = terms.get(license);
                if (!text) this.error('Missing license text for ' + label);
                index.add([label, add(text), '(shared terms)', credit].join(' ').trim());
            }
            this.emitFile({
                type: 'asset', fileName: 'license/index.txt', source: [...index].sort().join('\n') + '\n',
            });
        },
    };
    return { main, worker: (): Plugin => ({ name: 'aihub-worker-notices', generateBundle(_, bundle) { collect(bundle); } }) };
}
