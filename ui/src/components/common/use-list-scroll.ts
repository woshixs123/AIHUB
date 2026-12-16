import { useLayoutEffect, useRef } from 'react';
import { useHistory, useLocation } from 'react-router';

const positions = new Map<string, [string, number]>();

export function useListScroll(fetching: boolean): void {
    const location = useLocation();
    const history = useHistory();
    const key = location.pathname + location.search;
    const restore = useRef(history.action === 'POP');
    const started = useRef(false);
    useLayoutEffect(() => {
        const remember = (e: Event): void => {
            const el = e.target instanceof Element ? e.target : null;
            if (el && !el.closest('.cvat-projects-page,.cvat-tasks-page,.cvat-jobs-page,.cvat-project-page,.ant-layout')) return;
            const cls = el && Array.from(el.classList).find((name) => name.startsWith('cvat-') || name === 'ant-layout-content');
            positions.set(key, [cls || '', el ? el.scrollTop : window.scrollY]);
            if (positions.size > 64) positions.delete(positions.keys().next().value as string);
        };
        document.addEventListener('scroll', remember, true);
        return () => document.removeEventListener('scroll', remember, true);
    }, [key]);
    useLayoutEffect(() => {
        if (fetching) started.current = true;
        if (!restore.current || !started.current || fetching) return undefined;
        const saved = positions.get(key);
        const id = requestAnimationFrame(() => {
            if (saved) {
                const [cls, top] = saved;
                const element = cls ? document.querySelector('.' + CSS.escape(cls)) : null;
                (element || window).scrollTo(0, top);
            }
            restore.current = false;
        });
        return () => cancelAnimationFrame(id);
    }, [key, fetching]);
}
