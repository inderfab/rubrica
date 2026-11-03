/* Konfiguration Organigramm. Die Planer-Boxen entstehen aus den Funktionen der Kontakte (eine Box je Funktion,
   Titel ohne Nummer, sortiert nach der SIA-Nummer). Hier stehen nur die Regeln für die festen Boxen.
   Gilt nur für die automatische Vorbelegung; danach hat die manuelle Zuordnung Vorrang. */
window.ORG = {
  /* Funktionen der Bauherrenseite (SIA 101: Bauherr, Bauherrenvertreter, -unterstützung, -beratung) -> Auftraggeber/-in */
  AUFTRAGGEBER: /bauherr/,
  /* Funktionen der Gesamtleitung (SIA 102 Art. 3.4 / SIA 101: Architekt als Gesamtleiter, Generalplaner/Gesamtplaner)
     -> mittlere Box; ihr Titel ergibt sich aus der Funktion (z. B. «Architekt/in» oder «Gesamtplaner/in»). */
  HAUPTPLANER: /architekt|gesamtleit|gesamtplan|generalplan/,
  NICHT_HAUPTPLANER: /landschaft|innenarchitekt/,
  /* Personen mit dieser Rolle (z. B. «Nachbarprojekt») werden dort nicht vorbelegt */
  SKIP_ROLLE: /nachbar/i,
  /* Optionale Box «weitere Fachplaner»: übliche Fachplaner; aufgelistet werden die, für die noch keine Funktions-Box besteht */
  WEITERE: [
    { t: 'Bauingenieur/in', re: /bauingenieur/ },
    { t: 'Heizungsplaner/in', re: /heizung|hlk/ },
    { t: 'Lüftungsplaner/in', re: /lüftung|lueftung|hlk/ },
    { t: 'Sanitärplaner/in', re: /sanit|hlks/ },
    { t: 'Elektroplaner/in', re: /elektro/ },
    { t: 'Bauphysiker/in', re: /bauphysik/ },
    { t: 'Bauleiter/in', re: /bauleit/ }
  ]
};
