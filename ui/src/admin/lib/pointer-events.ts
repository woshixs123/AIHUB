// Radix 的 DismissableLayer 会把 `body { pointer-events: none }` 作为「打开时禁用外部点击」
// 的实现，并在关闭时把**进入时记下的原值**写回去：
//
//   // @radix-ui/react-dismissable-layer/dist/index.mjs
//   if (layersWithOutsidePointerEventsDisabled.size === 0) {
//     originalBodyPointerEvents = ownerDocument.body.style.pointerEvents;
//     ownerDocument.body.style.pointerEvents = 'none';
//   }
//
// `originalBodyPointerEvents` 是**模块级私有变量**，而 DropdownMenu 与 Dialog 分别来自
// 两个独立的包（各自打一份 DismissableLayer）。于是「菜单开着的时候打开 Dialog」会让
// Dialog 把 `none` 记成原值，关闭后整页 `pointer-events: none`，只能刷新恢复。
//
// 主修是不要在菜单开着时开 Dialog（见 pages/account.tsx 的 openFromMenu）；
// 这里只是兜底：Dialog 关闭后，确认页面上再没有别的浮层，才把残留的 none 清掉。
export function releaseBodyPointerEvents(): void {
    requestAnimationFrame(() => {
        // 关闭动画期间浮层还在 DOM 里（data-state="closed"），只认「真的还开着」的那些
        const stillOpen = document.querySelector(
            '[role="dialog"][data-state="open"], [role="menu"][data-state="open"], [role="listbox"][data-state="open"]',
        );
        if (stillOpen) return;
        if (document.body.style.pointerEvents === 'none') {
            document.body.style.pointerEvents = '';
        }
    });
}
