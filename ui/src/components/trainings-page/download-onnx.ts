import notification from 'antd/lib/notification';
import i18n from 'i18n';

export async function downloadTrainingOnnx(runId: number, name: string): Promise<void> {
    try {
        const response = await fetch(`/api/trainings/${runId}/onnx`, {
            credentials: 'same-origin',
            headers: { 'X-Locale': i18n.language },
        });
        if (!response.ok) {
            let description = response.statusText;
            try {
                const payload = await response.json() as { detail?: string };
                description = payload.detail || description;
            } catch {
                // Keep the HTTP status text when the server did not return JSON.
            }
            throw new Error(description);
        }
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = `${name}_${runId}.onnx`;
        anchor.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
        notification.error({
            message: i18n.t('Failed to download ONNX'),
            description: (error as Error).message,
        });
    }
}
