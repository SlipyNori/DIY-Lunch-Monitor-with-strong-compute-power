import { useShotStore } from '../stores/useShotStore';

export interface ShotProcessingMessage {
  state: 'capturing' | 'calculating' | 'failed';
  detail?: string;
}

/**
 * `shot_processing` from the server. In phase 1 every real capture ends with
 * `{state: "failed", detail}` (no measurement yet), shown as a transient card.
 */
export function handleShotProcessing(data: ShotProcessingMessage) {
  const shotStore = useShotStore.getState();
  if (data.state === 'failed') {
    shotStore.failShotProcessing(data.detail);
  } else {
    shotStore.startShotProcessing(data.state);
  }
}
