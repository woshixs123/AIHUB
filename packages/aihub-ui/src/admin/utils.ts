// 移植自上游 frontend/src/utils.ts。
// 兼容适配：上游的 handleError 依赖 axios（判断 AxiosError 并读 response.data.detail），
// 本项目后台不走 axios，错误由 api.ts 的 AdminApiError 统一携带 detail，
// 因此只保留 getInitials，其余删除。

export const getInitials = (name: string): string => {
    return name
        .split(' ')
        .slice(0, 2)
        .map((word) => word[0])
        .join('')
        .toUpperCase();
};
