export interface Word {
  w: string;
  start: number;
  end: number;
  wide_space?: boolean;
}

export interface Line {
  start: number;
  end: number;
  speaker: string;
  words: Word[];
}

export interface SpeakerStyle {
  name?: string;
  base_color?: string;
  active_color?: string;
  outline_color?: string;
}

export interface Styling {
  font_family: string;
  font_scale: number;
  alpha: number;
  position: string;
  bottom_margin: number;
  max_rows: number;
  gap_threshold: number;
  resume_threshold: number;
  countdown_template: string;
}

export interface KaraokeData {
  version?: number;
  language?: string;
  speakers: Record<string, SpeakerStyle>;
  styling: Styling;
  lines: Line[];
}

export interface TrackStatus {
  id: string;
  status: string;
  queue_position?: number | null;
  stage: string;
  stage_progress: number;
  overall_progress: number;
  detail: string;
  error: string | null;
  title: string;
}
