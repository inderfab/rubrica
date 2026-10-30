/* Konfiguration: Planer-Boxen und Zuordnungsregeln (Funktion/Rolle-Paar des Kontakts -> Box).
   Die Regeln gelten nur fuer die automatische Vorbelegung; danach gilt die manuelle Zuordnung. */
window.ORG = window.ORG || {};

/* Verfügbare Planer-Boxen in Anzeigereihenfolge. base = standardmässig immer sichtbar. */
ORG.CATALOG = [
  { k: 'bauingenieur', t: 'Bauingenieur/-in', base: true },
  { k: 'heizung', t: 'Heizungsplaner/-in', base: true },
  { k: 'lueftung', t: 'Lüftungsplaner/-in', base: true },
  { k: 'sanitaer', t: 'Sanitärplaner/-in', base: true },
  { k: 'elektro', t: 'Elektroplaner/-in', base: true },
  { k: 'bauphysik', t: 'Bauphysiker/-in', base: true },
  { k: 'bauleitung', t: 'Bauleiter/-in' },
  { k: 'landschaft', t: 'Landschaftsarchitekt/-in' },
  { k: 'geometer', t: 'Geometer/-in' },
  { k: 'geologe', t: 'Geologe/-in' },
  { k: 'brandschutz', t: 'Brandschutzplaner/-in' },
  { k: 'akustik', t: 'Akustiker/-in' },
  { k: 'fassade', t: 'Fassadenplaner/-in' },
  { k: 'spezialist', t: 'Spezialist/-innen' }
];

/* Regeln: Text in «Funktion» (Kleinbuchstaben) -> Boxen. stop: weitere Regeln für diese Person auslassen.
   skipRolle: Person überspringen, wenn «Rolle» passt (z. B. Nachbarprojekt). */
ORG.RULES = [
  { re: /bauherr/, boxes: ['auftraggeber'], stop: true },
  { re: /landschaft/, boxes: ['landschaft'], stop: true },
  { re: /architekt/, boxes: ['architekt'], skipRolle: /nachbar/i, stop: true },
  { re: /bauingenieur/, boxes: ['bauingenieur'] },
  { re: /hlks/, boxes: ['heizung', 'lueftung', 'sanitaer'] },
  { re: /hlk(?!s)/, boxes: ['heizung', 'lueftung'] },
  { re: /heizung/, boxes: ['heizung'] },
  { re: /lüftung|lueftung/, boxes: ['lueftung'] },
  { re: /sanit/, boxes: ['sanitaer'] },
  { re: /elektro/, boxes: ['elektro'] },
  { re: /bauphysik/, boxes: ['bauphysik'] },
  { re: /bauleitung/, boxes: ['bauleitung'] },
  { re: /geometer/, boxes: ['geometer'] },
  { re: /geologe/, boxes: ['geologe'] },
  { re: /brandschutz/, boxes: ['brandschutz'] },
  { re: /akustik/, boxes: ['akustik'] },
  { re: /fassade/, boxes: ['fassade'] },
  { re: /spezial/, boxes: ['spezialist'] }
];
