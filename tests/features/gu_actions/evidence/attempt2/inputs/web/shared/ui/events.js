export function createEvents() {
  const listeners = new Map();
  return {
    on(name, fn) {
      const set = listeners.get(name) || new Set();
      set.add(fn); listeners.set(name, set);
      return () => set.delete(fn);
    },
    emit(name, detail) { for (const fn of listeners.get(name) || []) fn(detail); },
  };
}
