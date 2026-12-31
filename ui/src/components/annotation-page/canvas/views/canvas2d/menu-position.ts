// Keep fixed canvas menus beside the pointer, including after expanding attributes.
import { useLayoutEffect, useRef } from 'react';

export default function useMenuPosition(left: number, top: number) {
    const ref = useRef<HTMLDivElement>(null);
    useLayoutEffect(() => {
        const menu = ref.current;
        if (!menu) return undefined;
        const position = (): void => {
            menu.style.left = String(Math.max(8, Math.min(left, window.innerWidth - menu.offsetWidth - 8))) + 'px';
            menu.style.top = String(Math.max(8, Math.min(top, window.innerHeight - menu.offsetHeight - 8))) + 'px';
        };
        const observer = new ResizeObserver(position);
        observer.observe(menu);
        const contentObserver = new MutationObserver(position);
        contentObserver.observe(menu, { childList: true, subtree: true });
        position();
        window.addEventListener('resize', position);
        return () => {
            observer.disconnect();
            contentObserver.disconnect();
            window.removeEventListener('resize', position);
        };
    });
    return ref;
}
