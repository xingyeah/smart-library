declare const pdfjsLib: any;

interface Window {
  libraryAppBack?: () => void;
  libraryAppOffline?: Set<number> | { has: (id: number) => boolean };
  libraryAppIsOffline?: boolean;
  libraryAppTurnPage?: (step: number) => Promise<void>;
  LibraryNative?: { koreaderFormats?: () => string };
  webkit?: {
    messageHandlers?: Record<string, { postMessage: (msg: any) => void }>;
  };
  pdfjsLib?: any;
}
