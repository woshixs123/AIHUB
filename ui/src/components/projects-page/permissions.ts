import type { Project, User } from 'cvat-core-wrapper';

export function canAssignProject(project: Project, user: User | null): boolean {
    return !!user && (user.isStaff || project.owner?.id === user.id);
}
