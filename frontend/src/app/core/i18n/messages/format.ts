/** The words inside formatted values (shared/format.ts). */
export const es = {
  of: (total: string) => `de ${total}`,
  now: 'ahora',
  secondsAgo: (n: number) => `hace ${n} s`,
  minutesAgo: (n: number) => `hace ${n} min`,
  hoursAgo: (n: number) => `hace ${n} h`,
};

export const en: typeof es = {
  of: (total) => `of ${total}`,
  now: 'now',
  secondsAgo: (n) => `${n} s ago`,
  minutesAgo: (n) => `${n} min ago`,
  hoursAgo: (n) => `${n} h ago`,
};
