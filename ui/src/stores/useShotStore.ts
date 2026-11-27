import { create } from 'zustand';
import type { Shot } from '../types/shot';

/** Duration to keep isNewShot true — covers the longest animation (shot-glow: 2s) */
const NEW_SHOT_DURATION_MS = 2500;
const SHOT_PROCESSING_TIMEOUT_MS = 30_000;
/** How long the transient "Capture failed" card stays up. */
export const SHOT_FAILURE_DISPLAY_MS = 4_000;
export type ShotProcessingPhase =
  'capturing' | 'calculating' | 'iwr_dump' | 'camera_processing' | 'hardware_enrichment';

interface ShotState {
  latestShot: Shot | null;
  shots: Shot[];
  isNewShot: boolean;
  shotProcessingPhase: ShotProcessingPhase | null;
  shotProcessingShotTimestamp: string | null;
  /** The last capture failed; cleared after SHOT_FAILURE_DISPLAY_MS. */
  shotProcessingFailed: boolean;
  /** Server-supplied reason for the failure, if any. */
  shotProcessingDetail: string | null;
  shotVersion: number;
  startShotProcessing: (phase: ShotProcessingPhase, shotTimestamp?: string) => void;
  finishShotProcessing: () => void;
  failShotProcessing: (detail?: string | null) => void;
  addShot: (shot: Shot) => void;
  updateShot: (shot: Shot) => void;
  setShots: (shots: Shot[]) => void;
  clearShots: () => void;
}

export const useShotStore = create<ShotState>((set) => {
  let timerRef: ReturnType<typeof setTimeout> | null = null;
  let processingTimerRef: ReturnType<typeof setTimeout> | null = null;
  let failureTimerRef: ReturnType<typeof setTimeout> | null = null;

  const clearFailure = () => {
    if (failureTimerRef) clearTimeout(failureTimerRef);
    failureTimerRef = null;
    return { shotProcessingFailed: false, shotProcessingDetail: null };
  };

  const finishShotProcessing = () => {
    if (processingTimerRef) clearTimeout(processingTimerRef);
    processingTimerRef = null;
    set({ shotProcessingPhase: null, shotProcessingShotTimestamp: null, ...clearFailure() });
  };

  return {
    latestShot: null,
    shots: [],
    isNewShot: false,
    shotProcessingPhase: null,
    shotProcessingShotTimestamp: null,
    shotProcessingFailed: false,
    shotProcessingDetail: null,
    shotVersion: 0,
    startShotProcessing: (shotProcessingPhase, shotProcessingShotTimestamp) => {
      if (processingTimerRef) clearTimeout(processingTimerRef);
      set({
        shotProcessingPhase,
        shotProcessingShotTimestamp: shotProcessingShotTimestamp ?? null,
        ...clearFailure(),
      });
      processingTimerRef = setTimeout(finishShotProcessing, SHOT_PROCESSING_TIMEOUT_MS);
    },
    finishShotProcessing,
    failShotProcessing: (detail) => {
      if (processingTimerRef) clearTimeout(processingTimerRef);
      processingTimerRef = null;
      clearFailure();
      set({
        shotProcessingPhase: null,
        shotProcessingShotTimestamp: null,
        shotProcessingFailed: true,
        shotProcessingDetail: detail || null,
      });
      failureTimerRef = setTimeout(() => set(clearFailure()), SHOT_FAILURE_DISPLAY_MS);
    },
    addShot: (shot) => {
      if (processingTimerRef) clearTimeout(processingTimerRef);
      processingTimerRef = null;
      set((state) => {
        const updated = [...state.shots, shot];
        const newShots = updated.length > 200 ? updated.slice(-200) : updated;
        return {
          latestShot: shot,
          shots: newShots,
          isNewShot: true,
          shotProcessingPhase: null,
          shotProcessingShotTimestamp: null,
          ...clearFailure(),
          shotVersion: state.shotVersion + 1,
        };
      });

      if (timerRef) clearTimeout(timerRef);
      timerRef = setTimeout(() => {
        set({ isNewShot: false });
      }, NEW_SHOT_DURATION_MS);
    },
    updateShot: (shot) =>
      set((state) => {
        const index = state.shots.findIndex((existing) => existing.timestamp === shot.timestamp);
        if (index < 0) return state;

        const shots = [...state.shots];
        shots[index] = shot;
        const completesPendingShot = state.shotProcessingShotTimestamp === shot.timestamp;
        if (completesPendingShot && processingTimerRef) {
          clearTimeout(processingTimerRef);
          processingTimerRef = null;
        }
        return {
          shots,
          latestShot: state.latestShot?.timestamp === shot.timestamp ? shot : state.latestShot,
          shotProcessingPhase: completesPendingShot ? null : state.shotProcessingPhase,
          shotProcessingShotTimestamp: completesPendingShot ? null : state.shotProcessingShotTimestamp,
        };
      }),
    setShots: (newShots) => {
      finishShotProcessing();
      set({
        shots: newShots,
        latestShot: newShots.length > 0 ? newShots[newShots.length - 1] : null,
      });
    },
    clearShots: () => {
      if (timerRef) clearTimeout(timerRef);
      if (processingTimerRef) clearTimeout(processingTimerRef);
      processingTimerRef = null;
      set({
        latestShot: null,
        shots: [],
        isNewShot: false,
        shotProcessingPhase: null,
        shotProcessingShotTimestamp: null,
        ...clearFailure(),
      });
    },
  };
});
