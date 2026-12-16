// 仅改写构建阶段的本地 workspace 版本，第三方依赖及完整性哈希保持原样。
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const [, , src, out] = process.argv;
const read = (file) => JSON.parse(readFileSync(join(src, file), 'utf8'));
const write = (file, data) => writeFileSync(join(out, file), JSON.stringify(data, null, 2) + '\n');
const lock = read('package-lock.json');
const paths = ['', 'ui', ...readdirSync(join(src, 'ui/packages')).map((name) => 'ui/packages/' + name)];
const manifests = paths.map((path) => [path, read(join(path, 'package.json'))]);
const versions = new Map(manifests.map(([, pkg]) => [pkg.name, pkg.version]));
const placeholder = '0.0.0';

if (lock.version !== versions.get(lock.name)) throw new Error('Root package version mismatch');
lock.version = placeholder;
for (const [path, pkg] of manifests) {
    const entry = lock.packages[path];
    if (!pkg.version || entry?.version !== pkg.version || (entry.name && entry.name !== pkg.name)) {
        throw new Error('Inconsistent workspace lock entry for ' + pkg.name);
    }
    for (const manifest of [pkg, entry]) {
        manifest.version = placeholder;
        for (const key of ['dependencies', 'devDependencies', 'optionalDependencies', 'peerDependencies']) {
            for (const [name, spec] of Object.entries(manifest[key] ?? {})) {
                if (versions.get(name) === spec) manifest[key][name] = placeholder;
            }
        }
    }
    mkdirSync(join(out, path), { recursive: true });
    write(join(path, 'package.json'), pkg);
}
write('package-lock.json', lock);
