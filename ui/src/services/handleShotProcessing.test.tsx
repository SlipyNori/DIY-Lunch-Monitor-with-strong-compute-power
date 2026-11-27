import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ShotProcessingArea } from '../components/ShotProcessingArea';
import { useShotStore } from '../stores/useShotStore';
import { handleShotProcessing } from './handleShotProcessing';

function renderArea() {
  const s = useShotStore.getState();
  return renderToString(
    <ShotProcessingArea
      phase={s.shotProcessingPhase}
      failed={s.shotProcessingFailed}
      failureDetail={s.shotProcessingDetail}
    >
      <div>Previous metrics</div>
    </ShotProcessingArea>
  );
}

describe('handleShotProcessing (phase 1 capture end state)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useShotStore.getState().clearShots();
  });

  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
  });

  it('shows "Capture failed: <detail>" after a failed capture', () => {
    handleShotProcessing({ state: 'capturing' });
    expect(renderArea()).toContain('Capturing…');

    handleShotProcessing({ state: 'failed', detail: 'measurement arrives in phase 2' });

    const s = useShotStore.getState();
    expect(s.shotProcessingPhase).toBeNull();
    expect(s.shotProcessingFailed).toBe(true);
    expect(s.shotProcessingDetail).toBe('measurement arrives in phase 2');
    const html = renderArea();
    expect(html).toContain('Capture failed: measurement arrives in phase 2');
    expect(html).not.toContain('Capturing…');
    expect(html).toContain('Previous metrics');
  });

  it('shows plain "Capture failed" when no detail is given', () => {
    handleShotProcessing({ state: 'failed' });

    const html = renderArea();
    expect(html).toContain('Capture failed');
    expect(html).not.toContain('Capture failed:');
  });

  it('clears the failure card after 4 s', () => {
    handleShotProcessing({ state: 'failed', detail: 'device disconnected' });

    vi.advanceTimersByTime(3_999);
    expect(useShotStore.getState().shotProcessingFailed).toBe(true);

    vi.advanceTimersByTime(1);
    const s = useShotStore.getState();
    expect(s.shotProcessingFailed).toBe(false);
    expect(s.shotProcessingDetail).toBeNull();
    expect(renderArea()).not.toContain('Capture failed');
  });

  it('a new capture replaces a showing failure card', () => {
    handleShotProcessing({ state: 'failed', detail: 'x' });
    handleShotProcessing({ state: 'capturing' });

    expect(useShotStore.getState().shotProcessingFailed).toBe(false);
    const html = renderArea();
    expect(html).toContain('Capturing…');
    expect(html).not.toContain('Capture failed');
  });
});
