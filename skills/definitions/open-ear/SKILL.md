---
name: open-ear
description: >-
  Build, customize, and integrate interactive musical ear-training exercises, pitch/interval/chord/scale recognition,
  FSRS spaced-repetition audio drills, and Tone.js WebAudio synthesis using OpenEar (ShacharHarshuv/open-ear).
  Use when working on ear training, music theory apps, Tone.js piano/synth playback, chord progressions, or audio training tools.
---

# OpenEar Skill (`ShacharHarshuv/open-ear`)

OpenEar is an open-source, cross-platform musical ear-training application (Web, Android, iOS via Angular 17 + Ionic 7 + Capacitor 7) powered by **Tone.js (`14.7.77`)**, sampled piano acoustics (`@audio-samples/piano-mp3-velocity10`), and **FSRS spaced repetition (`ts-fsrs`)**.

- **Local Repository inside Atlas:** `D:\Atlas\packages\open-ear`
- **Upstream Repository:** `https://github.com/ShacharHarshuv/open-ear.git`

---

## When to Activate This Skill

Activate `open-ear` whenever the user or agent needs to:
1. Run, modify, extend, or build **OpenEar** locally (`D:\Atlas\packages\open-ear`).
2. Author new musical ear-training exercises (intervals, scale degrees, triad inversions, chord progressions, notes in key, real-song chords).
3. Reuse OpenEar's **Tone.js synthesis & sample player (`PlayerService`)**, music-theory utilities (`notes`, `intervals`, `chords`, `harmony`, `keys`, `scale-degrees`, `transpose`), grammar-based sequence generators, or **FSRS spaced-repetition (`fsrs-exercise.ts`)** inside Atlas or another web/audio project.

---

## Architecture Reference (`D:\Atlas\packages\open-ear\src\app\exercise`)

### 1. Core Services & State
- **`PlayerService`** — Wrapper around **Tone.js** that schedules notes, chords, cadences, and multi-voice parts, returning a `Promise` that resolves cleanly when playback finishes.
- **`ExerciseService` (`src/app/exercise/exercise.service.ts`)** — Central registry (`_exerciseList`) exposing all available ear-training modules to the app.
- **`ExerciseStateService` (`src/app/exercise/exercise.page/state/exercise-state.service.ts`)** — Headless state machine managing question generation, cadence playback, user answers, repeat requests, adaptive settings, and **FSRS (`fsrs-exercise.ts`)** scheduling.
- **`ExercisePage` (`src/app/exercise/exercise.page/exercise.page.ts`)** — Ionic/Angular UI layer rendering answer grids (`answers-layout`), feedback indicators, and per-exercise explanations.

### 2. Built-In Exercise Modules (`src/app/exercise/exercises/`)
- `IntervalExercise` — Melodic and harmonic interval identification.
- `NotesInKeyExercise` — Solfege / scale-degree recognition relative to a tonic cadence.
- `ChordInKeyExercise` — Roman-numeral functional harmony (`I`, `ii`, `iii`, `IV`, `V`, `vi`, `vii°`) in context.
- `ChordTypeInKeyExercise` — Identifying chord qualities (major, minor, diminished, augmented, 7ths).
- `TriadInversionExercise` — Root position, 1st inversion, and 2nd inversion recognition.
- `CommonChordProgressionExercise` — Multi-chord progression dictation (`I–V–vi–IV`, `ii–V–I`, etc.).
- `NotesWithChords` — Hearing melody notes harmonized over underlying chords.
- `ChordsInRealSongsExercise` — Ear training synchronized with real YouTube song excerpts (`youtube-player`).

### 3. Music Theory & Grammar Utilities (`src/app/exercise/utility/`)
- `music/notes`, `music/NotesRange.ts`, `music/transpose.ts` — Note pitch parsing, MIDI number math, range clamping, and transposition.
- `music/intervals`, `music/scale-degrees`, `music/keys`, `music/chords`, `music/harmony` — Typed music-theory primitives and voice-leading helpers.
- `music/toSteadyPart.ts` — Converts note/chord arrays into steady Tone.js timeline events.
- `grammer/` (`compose-sequence-with-grammar.ts`, `no-repeats-rule.ts`, `accept-only.ts`) — Constraint-based random question generator preventing repetitive drills.

---

## How to Add a New Exercise

1. Create a folder under `src/app/exercise/exercises/<MyExercise>/`.
2. Implement the `Exercise.IExercise` interface using the composable factory helpers (`createExercise`, `composeExercise`) in `src/app/exercise/exercise-logic/`.
3. Define settings descriptors (`ExerciseSettingsData.ts`) and answer button layouts (`utility/answer-layouts/`).
4. Add unit tests using `ExerciseTest.ts` and `@ngneat/spectator` (`*.spec.ts`).
5. Register the exercise in `ExerciseService#_exerciseList` (`src/app/exercise/exercise.service.ts`).

---

## Local Development & Build Commands

Run inside `D:\Atlas\packages\open-ear`:

```powershell
# Install dependencies (uses pnpm or yarn; runs patch-package postinstall)
pnpm install

# Generate piano audio sample map & start live dev server
pnpm start          # runs preprocess + ionic serve (http://localhost:8100)

# Production web build
pnpm run build      # runs preprocess + ng build

# Run headless unit test suite
pnpm run ci
```
