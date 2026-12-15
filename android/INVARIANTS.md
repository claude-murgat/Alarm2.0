# Catalogue d'invariants Android — Alarme Murgat

Ce document est la **source de vérité** pour le comportement attendu de l'application
Android Alarme Murgat. Chaque invariant est une règle qui doit être VRAIE à tout moment
(ou après toute opération utilisateur / push / polling).

**Pour l'IA (ou l'humain) qui écrit des tests Espresso** : ne lis PAS le code Kotlin
pour écrire un test. Lis un invariant ici (`INV-ANDROID-XXX`) et écris un test qui
vérifie CETTE règle. Si un invariant te semble ambigu, lève une question dans la PR
description plutôt que d'interpréter depuis le code (le code peut être buggy).

Pour la spec **backend**, voir [tests/INVARIANTS.md](../tests/INVARIANTS.md). Ce
catalogue-ci couvre uniquement la partie client mobile (Kotlin + Espresso).

**Format** : `INV-ANDROID-XXX` stable. Ne jamais renuméroter.
**Criticité** : `C` (critical, alarme manquée / système cassé), `H` (high, bug utilisateur perceptible), `M` (medium, UX dégradée), `L` (low, cosmétique).
**Statut** : ✅ vérifié par tests existants, ⚠️ partiellement couvert, ❌ non testé, 🐛 bug connu / non implémenté.

**Numérotation par section** (espace réservé entre les sections pour ajouter) :
- `001-099` : sonnerie et alarme plein écran
- `100-199` : dashboard et UI principale
- `200-299` : acquittement
- `300-399` : heartbeat et connexion
- `400-499` : failover backend
- `500-599` : auth et session
- `600-699` : FCM et push
- `700-799` : plateforme Android
- `800-899` : tests et isolation

---

## État d'avancement global (2026-04-21, création)

| Catégorie | ✅ | ⚠️ | ❌ | 🐛 |
|---|---|---|---|---|
| 1. Sonnerie / alarme plein écran | 0 | 7 | 0 | 0 |
| 2. Dashboard et UI principale | 0 | 7 | 1 | 0 |
| 3. Acquittement | 0 | 9 | 0 | 0 |
| 4. Heartbeat et connexion | 0 | 5 | 0 | 0 |
| 5. Failover backend | 0 | 5 | 1 | 0 |
| 6. Auth et session | 0 | 8 | 0 | 0 |
| 7. FCM et push | 0 | 4 | 2 | 0 |
| 8. Plateforme Android | 0 | 4 | 0 | 1 (INV-ANDROID-704) |
| 9. Tests et isolation | 0 | 4 | 0 | 0 |

**Total : 58 invariants**, 22 tests Espresso existants (`AlarmE2ETest.kt`) couvrant partiellement 53 invariants (⚠️), 4 non testés (❌), 1 bug connu 🐛 (reprise post-boot non implémentée), 9 questions ouvertes en bas du document.

**Principe à retenir** : aucun invariant n'est encore en ✅ car aucun test n'a été
revu par mutation testing sur l'Android. Les ⚠️ signalent que le test existant
*touche* l'invariant mais n'a pas été renforcé contre des mutations. Avant de
passer à ✅, il faut un test qui casse si on mute la ligne de logique concernée.

---

## 1. Sonnerie et alarme plein écran

### INV-ANDROID-001 [C] ⚠️ AlarmActivity s'affiche en plein écran sur écran verrouillé
Quand le polling détecte une alarme active (`currentAlarm != null`, ID différent du dernier affiché), le service lance `AlarmActivity` via un full-screen intent notification (mécanisme Android 10+). L'activité s'affiche par-dessus l'écran verrouillé.
- **Pourquoi** : l'utilisateur de garde peut être en train de dormir, téléphone verrouillé. Une alarme critique doit apparaître sans nécessiter de déverrouiller.
- **Dépendances plateforme** : permissions `USE_FULL_SCREEN_INTENT` + `POST_NOTIFICATIONS` + manifest `showOnLockScreen="true"` + `turnScreenOn="true"` + `showWhenLocked="true"` sur AlarmActivity.
- **Couverture** : implicite via `test02_activeAlarmShowsOnDashboardWithDuration` (vérifie la carte hero) et `test15_alarmReceivedWhileInBackground` (app en background). Aucun test ne vérifie explicitement le comportement écran verrouillé (nécessite `uiDevice.sleep()` + vérifier que l'activité s'affiche après).
- **Manque** : test Espresso avec `uiDevice.sleep()` + injection d'alarme + vérification que AlarmActivity est au premier plan.

### INV-ANDROID-002 [C] ⚠️ Sonnerie démarre avec AlarmActivity et boucle jusqu'à l'ack
`AlarmSoundManager.startAlarmSound()` lit la ringtone `RingtoneManager.TYPE_ALARM` sur `AudioAttributes.USAGE_ALARM`, `isLooping=true`. La sonnerie ne s'arrête que via `stopAlarmSound()` appelé explicitement après ack ou destroy.
- **Pourquoi** : l'utilisateur peut être à distance du téléphone. Une alarme qui joue 5s puis se tait = ratée.
- **Couverture** : indirect (test03_acknowledgeShowsStatusAndRemainingTime vérifie que l'ack trigger stopAlarmSound via l'absence de sonnerie ensuite — mais l'absence n'est pas vérifiée directement).
- **Manque** : test qui vérifie `soundManager.isPlaying() == true` après alarme affichée.

### INV-ANDROID-003 [C] ⚠️ Volume forcé à 50% du maximum sur le stream alarme (révisé 2026-06-04)
À chaque `startAlarmSound()`, `audioManager.setStreamVolume(STREAM_ALARM, (maxVol * 0.5f).toInt(), 0)` est appelé. Le même code sert pour la sonnerie alarme métier et pour la sonnerie « hors connexion » (cf INV-ANDROID-007).
- **Pourquoi** : si l'utilisateur a baissé son volume la veille, la sonnerie doit quand même être audible. Le stream ALARM est par design non affecté par le mode silencieux. La cible 50% est un compromis entre audibilité (toujours réveille) et agressivité ergonomique (le 100% saturait à l'oreille sur les appareils d'astreinte testés Crosscall où max=15).
- **Changement 2026-06-04** : valeur passée de `maxVol` à `(maxVol * 0.5f).toInt()`. Décision business propriétaire après retour terrain « trop fort, agressif au réveil ». 50% reste loin au-dessus du seuil de réveil.
- **Effet de bord persistant** : `setStreamVolume` écrit la valeur dans le réglage système (pas juste le lecteur). Si l'utilisateur ajuste manuellement, la prochaine sonnerie rebascule à 50%. `stopAlarmSound()` ne restaure pas l'ancienne valeur (inchangé vs version max).
- **Manque** : aucun test ne vérifie le volume du stream après déclenchement (manque préexistant, indépendant du changement de cible).

### INV-ANDROID-004 [C] ✅ Back button désactivé dans AlarmActivity (amendé le 2026-11-10)
Le retour (bouton ou geste) ne ferme pas l'activité et ne coupe pas la sonnerie. L'utilisateur doit acquitter (ou utiliser "Retour au dashboard" qui ne ferme que l'activité, pas l'alarme sous-jacente).
- **Pourquoi** : éviter qu'un geste réflexe fasse manquer une alarme.
- **Amendement du 2026-11-10 (targetSdk 36, INV-ANDROID-708)** : avec le retour prédictif d'Android 16, `onBackPressed()` n'est plus appelé ; le retour est bloqué par un rappel `OnBackPressedDispatcher` toujours actif.
- **Couverture** : Espresso `SystemBarsTest.retour_ne_ferme_pas_l_ecran_d_alarme_qui_sonne_toujours` (retour du système par UiAutomator). RED sur l'AVD Android 16 avec targetSdk 36 et l'ancien `onBackPressed()` : l'écran se fermait et la sonnerie s'arrêtait.

### INV-ANDROID-005 [H] ⚠️ Pulsation rouge animée pendant alarme active
AlarmActivity anime le background entre `#B71C1C` et `#D32F2F` (1s, reverse infinite) et l'icône scale 1.0 → 1.2 (600ms, reverse infinite).
- **Pourquoi** : signaler visuellement l'urgence en complément de la sonnerie (utilisateur malentendant, téléphone dans la poche).
- **Manque** : aucun test ne vérifie que les animations sont démarrées (difficile à tester, peut être considéré L ou M après debate).

### INV-ANDROID-006 [H] ⚠️ Transition rouge → vert après ack depuis AlarmActivity
Après `acknowledgeAlarm` réussi depuis AlarmActivity : `stopPulseAnimations()`, background anime vers `#1B5E20` (600ms), le bouton ACK + hint est masqué, un bloc confirmation + ArcTimer apparaît (fade-in 400ms).
- **Pourquoi** : feedback utilisateur clair. L'utilisateur doit voir "c'est pris en compte" sans ambiguïté.
- **Couverture** : test03 vérifie l'apparition de `ackStatusText="Acquittée"` (côté dashboard), pas l'animation AlarmActivity.

### INV-ANDROID-007 [C] ⚠️ Sonnerie "connexion perdue" utilise aussi le stream ALARM
Quand `heartbeatLostAlarm` ou `authErrorAlarm` passent true, `connectionLostSoundManager.startAlarmSound()` est démarré (même mécanisme que l'alarme standard).
- **Pourquoi** : une perte de connexion prolongée = même criticité qu'une alarme (on ne recevra rien).
- **Note 2026-06-03** (révision) : la gâchette de `heartbeatLostAlarm` est définie par INV-ANDROID-308 (absence de SMS `[ALARME-MURGAT-PING]` pendant 5 min après perte heartbeat HTTP). Le **canal sonore et son comportement sont inchangés** — seule la condition d'armement évolue (l'ancienne formulation 2026-05-26 « heartbeat + noNetwork au sens INV-305 » est obsolète depuis le pivot INV-308). `authErrorAlarm` reste indépendant : la sonnerie sur erreur d'auth ne dépend PAS de l'état réseau (token expiré = action manuelle requise quelle que soit la connectivité).
- **Couverture** : test09 vérifie l'affichage du bandeau, pas la sonnerie audio.
- **Manque** : test qui vérifie l'état du MediaPlayer après `heartbeatLostAlarm=true`.

### INV-ANDROID-008 [H] ✅ Compte test : l'alarme s'affiche mais le téléphone ne sonne pas (2026-10-22)
Au login, l'app mémorise `user.is_test` (réponse de `POST /api/auth/login`, INV-151) dans `alarm_prefs`, clé `is_test` (absente → `false`). Si elle vaut `true`, une alarme active ne lance **pas** la sonnerie, ni depuis le service (app fermée), ni depuis le dashboard, ni depuis l'écran d'alarme. Le reste ne change pas : écran d'alarme plein écran, notification, bouton d'acquittement, heartbeat.
- **Seule la sonnerie d'alarme est coupée** : les sonneries « connexion perdue » et « session expirée » (INV-ANDROID-007) sonnent toujours sur un compte test (choix du propriétaire).
- **Pourquoi** : cf INV-151.
- **Couverture** : Espresso `AlarmTestAccountTest` : compte test → alarme affichée (dashboard + écran d'alarme) sans sonnerie ; compte normal → sonne (témoin : prouve que le son marche sur l'appareil de test) ; login → `is_test` mémorisé.

---

## 2. Dashboard et UI principale

### INV-ANDROID-009 [C] ✅ Multi-site : toutes les alarmes en cours sont affichées, chacune avec son site (2026-10-23)
L'app traite **la liste** des alarmes en cours (`GET /api/alarms/active`), pas seulement la première :
- l'écran d'alarme plein écran affiche le **site en gros** (`site` de l'alarme, INV-155 ; « Astreinte » si vide) ;
- avec deux alarmes ou plus, l'écran les **liste**, chacune avec son site, son titre et **son propre bouton d'acquittement** ;
- la **sonnerie continue tant qu'il reste au moins une alarme non acquittée**, et s'arrête quand toutes le sont (ou sont résolues, INV-ANDROID-210) ;
- le dashboard et la notification indiquent le site (et le nombre d'alarmes s'il y en a plusieurs) ;
- le push FCM d'alarme porte `site` dans ses données.
- **Pourquoi** : Izeron et Beaufort, une seule app et une seule équipe de garde (INV-155). Une alarme Beaufort pendant une alarme Izeron doit être vue et acquittée à part. Choix du propriétaire du 2026-10-23.
- **Implémentation** : la liste vient de `GET /api/alarms/mine` (déjà une liste, alarmes à acquitter en tête). Un push `alarm_resolved` (INV-ANDROID-210) retire **son** alarme de la liste ; sonnerie coupée et écran fermé seulement s'il ne reste rien à acquitter / plus rien. Le dashboard garde une seule carte hero (la première alarme à acquitter, son bouton acquitte celle-là) ; sa ligne d'état donne les sites (« Alarme active · 2 alarmes : Izeron, Beaufort »). Backend sans `site` (d'avant INV-155) : toutes les alarmes s'affichent « Astreinte ».
- **Couverture** : Espresso `AlarmMultiSiteTest` (une alarme → site en gros ; site vide → « Astreinte » ; deux alarmes listées, un bouton chacune ; acquitter Izeron → Beaufort reste et sonne ; acquitter les deux → plus de sonnerie ; résolution d'Izeron → Beaufort reste affichée et sonne ; dashboard + notifications → « 2 alarmes », Izeron, Beaufort). 7/7 verts sur émulateur (AVD alarm_repro, 2026-10-23), avec AlarmResolutionTest, AlarmTestAccountTest et AlarmEscalationPushTest sans régression.

### INV-ANDROID-010 [H] ✅ Le rôle admin est mémorisé au login, relu au démarrage, effacé au logout (2026-10-29)
Au login, l'app mémorise `user.is_admin` (réponse de `POST /api/auth/login`) dans `alarm_prefs`, clé `is_admin` (absente → `false`). Au démarrage du dashboard, elle relit le rôle une fois par `GET /api/auth/me` (le rôle a pu changer depuis le login) ; en cas d'échec, la valeur mémorisée reste. Le logout efface toutes les prefs, donc `is_admin`.
- **Pourquoi** : le menu (INV-ANDROID-011) affiche les entrées d'administration selon ce rôle, sans demander le mot de passe à nouveau. Plan du propriétaire du 2026-10-29.
- **Ce n'est pas une sécurité** : le serveur reste le seul garde (`get_current_admin`, 403). Une app modifiée qui forcerait `is_admin` n'obtiendrait rien de plus.
- **Couverture** : Espresso `AlarmMenuAdminTest::login_memorise_is_admin`, `::role_admin_relu_au_demarrage_du_dashboard`, `::logout_efface_is_admin`. Verts sur émulateur (AVD alarm_repro, 2026-10-29).

### INV-ANDROID-011 [H] ✅ Menu latéral : écrans pour tous, et écrans admin cachés aux autres (2026-10-29)
Le menu latéral du dashboard propose :
- **pour tous** : « Tableau de bord » (ferme le menu) ; « Alarmes » (historique de tous les sites, `GET /api/alarms/?days=N`, filtre par site — y compris « Astreinte » pour une alarme sans site — et par période 10 / 30 / 90 jours) ; « Escalade » (alarme en cours, son site et son palier, puis la chaîne avec qui est de garde et qui est appelé, `GET /api/alarms/active/escalation`) ; « Sites et modems » (une ligne par passerelle : site, `gateway_id`, barres de signal, techno, dBm, heure du dernier rapport, `GET /api/system/modem-status` → `gateways`, INV-158 ; backend d'avant : une seule ligne depuis le premier niveau) ; « Mise à jour » (INV-ANDROID-706, 2026-11-09 ; au singulier depuis le 2026-11-10) ;
- **pour les admins seulement** (entrées `GONE` sinon, selon INV-ANDROID-010) : « Équipe » (liste, création nom / mot de passe / téléphone / admin / compte test, suppression après confirmation, modification du téléphone — vide efface le numéro) ; « Chaîne d'escalade » (ordre modifié par ▲ / ▼ puis enregistré par `POST /api/config/escalation/bulk`, délai d'escalade et délai avant SMS et appel) ; « Supervision » (nœuds du cluster avec lieu, rôle et état, INV-161 — une ligne par nœud « `<machine>` · `<nœud>` · `<Lieu>` », ex. « alarm-3 · node6 · Izeron », suivie de « · bientôt obsolète » si `retiring` ; titre de section « Cluster — réponse de `<local_machine>` · `<local_node>` » ; backend d'avant sans `machine` / `local_machine` → le nœud seul, sans `retiring` → pas obsolète (décision du propriétaire 2026-11-05, cluster à 7 nœuds) ; **un seul cluster, affiché en groupes** sous un petit en-tête chacun, dans cet ordre : « Izeron » (alarm-3, alarm-4), « Beaufort » (alarm-1, alarm-2), « OVH », puis « Legacy (Izeron) » en dernier (onsite-1, onsite-2) — un groupe d'un autre nom se place avant « Legacy (Izeron) » ; le groupe d'un nœud est son champ `group` s'il est non vide, sinon « Legacy (Izeron) » si `retiring`, sinon son lieu ; les lignes gardent leur format ; backend d'avant sans `group` ni `retiring` → groupes par lieu (décision du propriétaire 2026-11-05) ; KPI des 8 dernières semaines ; 50 derniers événements d'audit).
- **403** : tout écran qui reçoit un 403 affiche « Réservé aux administrateurs » et se ferme. Les autres erreurs affichent un toast (avec le `detail` du serveur, ex. format de téléphone invalide) et laissent l'écran ouvert.
- **Hors périmètre** : l'app ne résout pas d'alarme (`POST /alarms/{id}/resolve` est réservé à l'admin web) ; on ne peut pas ajouter ni retirer quelqu'un de la chaîne depuis l'app (seulement réordonner) ; les écrans ne se rafraîchissent pas seuls (on les rouvre).
- **Pourquoi** : plan du propriétaire du 2026-10-29 : retrouver dans l'app ce que le web montre, sans ouvrir un navigateur en astreinte.
- **Couverture** : Espresso `AlarmMenuAdminTest` : `non_admin_ne_voit_pas_les_entrees_admin`, `admin_voit_les_entrees_admin`, `chaque_entree_du_menu_ouvre_son_ecran`, `ecran_alarmes_tous_les_sites_filtre_par_site_et_periode`, `ecran_escalade_alarme_palier_et_chaine`, `ecran_sites_et_modems_une_ligne_par_passerelle`, `ecran_equipe_liste_et_suppression_apres_confirmation`, `ecran_equipe_creation_et_telephone`, `ecran_chaine_reordonne_enregistre_et_regle_les_delais`, `ecran_supervision_cluster_kpi_et_audit` (7 nœuds, machine, « bientôt obsolète »), `ecran_supervision_backend_sans_machine_affiche_le_noeud`, `ecran_admin_ferme_sur_403`. Verts sur émulateur (AVD alarm_repro, 2026-10-29) : 16/16, sans régression sur AlarmMultiSiteTest, AlarmResolutionTest, AlarmTestAccountTest, LogoutDeviceTest ; classe complète 18/18 le 2026-11-05. Groupes du cluster : Espresso `SupervisionClusterGroupsTest` : `groupes_calcules_sans_champ_group` (7 nœuds, en-têtes dans l'ordre, alarm-3 sous Izeron, onsite-1 sous Legacy (Izeron)), `groupes_du_backend_champ_group` (`group` prime, `group` vide → calculé), `backend_d_avant_sans_group_ni_retiring_groupes_par_lieu`. RED 3/3 puis verts 3/3 sur émulateur (AVD alarm_repro, 2026-11-05).

### INV-ANDROID-012 [M] ✅ Version de l'app et nœud qui répond en bas du menu (2026-10-29)
Sous « Se déconnecter » : « Version `<BuildConfig.VERSION_NAME>` · nœud `<local_machine>` · `<local_node>` (`<Lieu>`) » (ex. « nœud alarm-4 · node7 (Izeron) » ; backend d'avant sans `local_machine` → « nœud node7 (Izeron) », 2026-11-05). `VERSION_NAME` = numéro de la release GitHub (`1.6.1` pour l'APK de `v1.6.1`, INV-ANDROID-109). `local_node` et `local_location` viennent de `GET /api/cluster` (public, lieu au format INV-161), lu une fois au démarrage du dashboard ; réponse en erreur (dont 503 sans Patroni) ou serveur injoignable → « nœud ? » ; lieu inconnu → pas de parenthèses. Plus de version du serveur ici : elle est dans le pied de page web (INV-166).
- **Pourquoi** : décision du propriétaire du 2026-10-29 (« uniquement le nœud et la bonne version ») : la version affichée doit être celle de la release GitHub installée, et le nœud indique quel backend répond pendant une bascule ou pour un rapport de bug.
- **Couverture** : Espresso `AlarmMenuAdminTest::version_et_noeud_en_bas_du_menu`, `::noeud_sans_machine_affiche_le_nom_du_noeud`, `::noeud_inconnu_affiche_point_d_interrogation`. Verts sur émulateur (AVD alarm_repro, 2026-10-29, classe complète 16/16 ; 18/18 le 2026-11-05).

### INV-ANDROID-100 [C] ⚠️ Carte hero reflète l'état courant : calm / active / acked
`DashboardActivity.updateStatus()` (1Hz) synchronise la carte avec `AlarmPollingService.currentAlarm` :
- pas d'alarme → `⚪ Tout est calme`, card drawable `card_calm`, texte gris, titre/message/duration/bouton GONE.
- alarme `status=active` → `🔴 Alarme active`, drawable `card_alarm_active` (avec pulsation alpha 1 ↔ 0.85, infinite reverse), texte rouge, bouton ACK VISIBLE, sonnerie démarrée.
- alarme `status=acknowledged` → `🟢 Acquittée` (par nous) ou `Acquittée par X` (autre), drawable `card_alarm_acked`, texte vert, bouton GONE, ArcTimer VISIBLE, sonnerie arrêtée.
- **Un seul indicateur d'état** (amendé le 2026-11-10, demande du propriétaire) : la pastille ⚪ / 🔴 / 🟢 en tête du texte. Plus de point coloré à côté de la ligne (`alarmDot`) : il doublait la pastille (« ● ⚪ Tout est calme »). Le fond de la carte, la couleur du texte et la pulsation de l'alarme active ne changent pas.
- **Pourquoi** : vue d'ensemble immédiate sans scroller / naviguer.
- **Couverture** : test01 (calm), test02 (active), test03/test19 (acked par nous/autre), test08 (retour calm après résolution), test35 (un seul indicateur sur la ligne, calme puis alarme active en rouge ; RED puis vert sur émulateur, AVD alarm_repro, 2026-11-10).

### INV-ANDROID-101 [H] ⚠️ Badge escalade affiche la position si dans la chaîne
Si `escalation_position > 0` en SharedPreferences → badge `"ESCALADE n°N"` avec drawable `badge_escalation`. Sinon `GONE`.
- **Pourquoi** : l'utilisateur doit savoir où il est dans la chaîne pour comprendre quand il sera appelé.
- **Dépendance** : position mise à jour au login + via FCM `type=escalation_update` (voir INV-ANDROID-602).

### INV-ANDROID-102 [H] ⚠️ Label "Actuellement de garde" visible UNIQUEMENT si is_oncall
Label distinct du badge escalade. Affiché si `is_oncall=true` (user position 1 effective). Position 2/3 dans la chaîne → badge visible, label GONE.
- **Pourquoi** : différencier "je suis dans la chaîne" (je serai peut-être appelé) de "je suis le premier appelé maintenant".

### INV-ANDROID-103 [M] ⚠️ Statut système 3 états : Connecté / En attente / Déconnecté
Calcul dans `updateStatus()` :
- `isRunning && lastHeartbeatOk` → `● Connecté au serveur` (vert)
- `!isRunning && !isOncall` → `● En attente` (orange, non-astreinte attendant un push FCM)
- sinon → `● Déconnecté` (rouge)
- **Pourquoi** : comprendre pourquoi on ne reçoit (pas) d'alarme.
- **Manque** : aucun test ne couvre l'état "En attente" spécifique au mode veille.

### INV-ANDROID-104 [H] ⚠️ Alerte "Connexion perdue" : bandeau permanent, pas toast — découplé de la sonnerie (révisé 2026-06-03 sur INV-308)
Le bandeau "Connexion perdue avec le serveur" doit apparaître **dès que le heartbeat est perdu** (sans attendre la condition de sonnerie d'INV-ANDROID-308). La sonnerie locale, elle, n'est armée que si **aucun SMS `[ALARME-MURGAT-PING]` du backend** n'est arrivé dans les 5 min suivant la perte de heartbeat.

2 drapeaux distincts dans `AlarmPollingService` :
- `heartbeatLostVisual` (info) → `elapsed >= 120 000ms` depuis dernier heartbeat 2xx → bandeau VISIBLE, **pas de son**.
- `heartbeatLostAlarm` (action) → `heartbeatLostVisual && elapsed >= 5*60_000ms && lastPingReceivedElapsedMs < heartbeatLostSince` (cf INV-308) → bandeau VISIBLE + sonnerie locale.
- `authErrorAlarm` (inchangé) → message personnalisé, bouton "Reconnexion" VISIBLE, sonnerie déclenchée (indépendant de l'état réseau, cf INV-007).

Textes du bandeau :
- `heartbeatLostVisual` sans condition de sonnerie atteinte → "Serveur injoignable — vous recevrez les alarmes par SMS si nécessaire" (texte rassurant, pas de panique). C'est aussi le texte pendant la fenêtre 5 min si au moins un SMS PING est arrivé après `heartbeatLostSince`.
- `heartbeatLostAlarm` (5 min écoulées sans aucun SMS PING) → "Connexion perdue — déplacez-vous pour retrouver du réseau" (texte d'action, accompagné de la sonnerie).
- `authErrorAlarm` → message personnalisé (ex: "Votre session a expiré..."), bouton "Reconnexion" VISIBLE.

- **Pourquoi** : un toast qui disparaît en 3s = l'utilisateur ne le voit pas s'il n'a pas le téléphone en main. Un bandeau permanent force la lecture. Distinguer info-only vs action-required évite le cri-loup.
- **Diagnostic cause d'échec (2026-06-15)** : `onHeartbeatFail(reason)` reçoit désormais la cause de l'échec (`"HTTP 401"`, `"HTTP 500"`, `"reseau KO (<msg>)"`) depuis l'appelant (`startHeartbeat`), qui l'extrait de `response.code()` ou `e.message`. Avant, `onHeartbeatFail()` était appelée sans argument → l'info était jetée, impossible de savoir pourquoi le heartbeat tombait (ex: heartbeat KO juste après un login réussi sur le même backend). La cause est loguée dans `AppLogger` sur **transition seulement** (1er échec, passage des 120s) **+ changement de cause** (ex: `HTTP 401 → reseau KO`), jamais à chaque tick — le heartbeat tape à 3s, logger chaque échec saturerait le buffer 500 entrées en ~25 min. La variable companion `lastHeartbeatFailReason` mémorise la dernière cause pour détecter les changements. Le 503 (replica) garde son comportement (`needsUrlSwitch`, pas d'armement de perte) mais est tracé une fois par transition.
- **Statut** : architecture INV-308 (absence SMS) à implémenter — le code 2026-05-27 (drapeaux companion dans `AlarmPollingService.kt`) reste structurellement valable, seule la condition d'armement de `heartbeatLostAlarm` change (consulte `lastPingReceivedElapsedMs` au lieu de `NetworkAvailabilityMonitor.isNoNetwork`). Tracé cause d'échec ajouté 2026-06-15.
- **Couverture** : ⚠️ tests Espresso à étoffer (test09 actuel ne distingue pas encore les 2 textes, ni le tracé de cause). À ajouter dans la PR d'implémentation INV-308.

### INV-ANDROID-105 [M] ⚠️ Historique affiché = 10 derniers jours filtrés sur resolved/acknowledged
`getAlarmHistory(days=10)` appelé toutes les 10s, filtré côté client sur `status in {resolved, acknowledged}`. Affichage en liste chronologique avec timeline (dot + ligne) côté gauche.
- **Pourquoi** : contexte récent pour l'opérateur sans scroller 90 jours.
- **Couverture** : test07 (présence d'une alarme résolue).

### INV-ANDROID-106 [L] ⚠️ Durée "Active depuis X" calculée client-side depuis created_at
`computeDuration(alarm.created_at)` produit `"Nh Mmin"`, `"Mmin"`, ou `"quelques secondes"`. Le parsing assume UTC ISO 8601 et utilise `System.currentTimeMillis()` comme référence.
- **Pourquoi** : lisibilité. Dépend de l'horloge du téléphone (désynchro possible avec backend).
- **Couverture** : test02 vérifie la présence du substring "depuis", pas la valeur calculée.

### INV-ANDROID-107 [M] ❌ Bouton aide flottant exporte les 500 derniers logs via share intent
`helpFab.setOnClickListener { shareLogs() }` → `Intent.ACTION_SEND` MIME `text/plain` avec contenu `AppLogger.exportLogs(userName, version)`. Le contenu inclut un en-tête (user, version, device, Android, timestamp, count) + les 500 dernières entrées au format `[ts] tag: message`.
- **Pourquoi** : debug à distance par l'équipe technique sans accès ADB. Mesure de résilience opérationnelle.
- **Manque** : aucun test ne vérifie la présence du bouton ni l'envoi du share intent.

### INV-ANDROID-108 [M] ❌ Bouton "Envoyer les logs" sur la page de login (pré-auth) + diagnostic login tracé — révisé 2026-06-15
`shareLogsButton.setOnClickListener { shareLogs() }` sur `MainActivity` → mêmes `AppLogger.exportLogs(...)` + `Intent.ACTION_SEND` que INV-ANDROID-107. `user_name` = `"(non connecté)"` dans l'en-tête du export puisque la session n'a pas encore d'identité confirmée.
- **Pourquoi** : INV-ANDROID-107 n'est accessible qu'une fois loggé. Si le login échoue (URL backend inaccessible, timeout réseau, mauvais credentials), l'opérateur ne pouvait pas exporter les logs depuis l'app — il fallait passer par ADB ou re-essayer indéfiniment. Le bouton login est explicitement conçu pour les diagnostics réseau au démarrage (rotation des URLs cluster, certificats, DNS).
- **Tracé du flow login (2026-06-15)** : `MainActivity.login()` émet des events `AppLogger.log("Login", ...)` à chaque étape — tentative (user + URL courante), résultat de chaque essai (`HTTP <code>` ou `reseau KO (<msg>)`) y compris pendant la rotation des 3 URLs, succès (user/oncall/pos), ou échec définitif avec le code et le message affiché. Avant ce changement, aucune trace côté `AppLogger` : un login en échec (401, timeout, serveur down) n'apparaissait PAS dans l'export, rendant le bouton inutile pour diagnostiquer justement le cas qu'il vise.
- **Message clair (2026-06-15)** : `loginErrorMessage(code)` traduit la cause en message lisible (`401` → "Identifiants incorrects (nom ou mot de passe)", `429` → "Trop de tentatives — réessayez dans 1 minute", `5xx` → "Serveur en erreur", `null`/réseau → "Serveur injoignable — vérifiez votre connexion réseau"). Remplace l'ancien `"Échec de connexion : 401"` cryptique. `ApiClient.currentBaseUrl()` ajouté pour exposer l'URL backend courante aux logs.
- **Privacy (anti-fuite cross-user)** : `AppLogger.clear()` est appelé dans la procédure logout de `DashboardActivity` (cf code) **avant** de revenir à `MainActivity`. Garantit que le contenu de `AppLogger` au moment du clic « Envoyer les logs » sur l'écran de login ne contient QUE les events de la session courante (pré-login) ou ceux du démarrage app si pas de session précédente — jamais ceux d'un user A précédemment déconnecté.
- **Statut** : code implémenté 2026-06-04, tracé login + messages clairs 2026-06-15 (cf `MainActivity.login()` / `loginErrorMessage()` / `shareLogs()` + `ApiClient.currentBaseUrl()` + `AppLogger.clear()` dans `DashboardActivity.logout()`).
- **Manque** : aucun test ne vérifie la présence du bouton, l'envoi du share intent, le clear au logout, ni les events de login tracés. Tests Espresso à ajouter dans une PR follow-up.

### INV-ANDROID-109 [H] ❌ Version de build dérivée automatiquement de git (anti-bump-manquant) — 2026-06-12
`versionCode` et `versionName` du `defaultConfig` Gradle sont calculés au build time depuis git, pas hardcodés :
- `versionCode = git rev-list --count HEAD` (nombre total de commits, monotone)
- `versionName` = **le tag de release GitHub sans le `v`** (`git describe --tags --match 'v*' --dirty`) : `1.6.0` pour l'APK de la release `v1.6.0`, `1.6.0-3-gabc1234` pour un build 3 commits après, suffixe `-dirty` si un fichier suivi est modifié (2026-10-29 : avant, `1.0.<commits>-<sha>` ne ressemblait jamais à la version affichée sur GitHub)
- La release `vX.Y.Z` n'est publiée que si le fichier `VERSION` à la racine vaut `X.Y.Z` (garde de `android-release.yml`) : le serveur affiche ce fichier (INV-164), l'app et le web annoncent donc la même version.
- Sans tag `v*` accessible (checkout shallow) : `versionName = "1.0.${gitCommitCount}-${gitShortSha}[-dirty]"`
- Si git inaccessible (rare, build hors repo) : fallback `versionCode=1`, `versionName="1.0.1-unknown"`

La version apparaît dans **toutes les exports `AppLogger.exportLogs()`** via l'en-tête (cf INV-ANDROID-107/108). Permet de tracer une session loguée à un commit exact.
- **Pourquoi** : élimine la classe entière de bugs « j'ai oublié de bumper la version dans build.gradle » — chaque commit produit automatiquement une version distincte et traçable. Avant, `versionCode=1` et `versionName="1.0"` étaient hardcodés : deux APK construits à des moments différents avaient la même version, impossible de savoir lequel produisait les logs ou les remontées Crashlytics.
- **Trade-off `-dirty`** : un build avec working tree non-commité hérite du sha du dernier commit + suffixe `-dirty`. Volontaire : on voit immédiatement qu'un APK ne correspond à aucun commit pushé (utile en debug local, à éviter en distribution).
- **Pas d'effet sur la signature** : la build n'utilise toujours pas de signing config explicite ; les release-builds sont signés en post avec la debug-keystore (cf scripts/build_apk_release.sh à venir).
- **Statut** : implémenté 2026-06-12 dans `android/app/build.gradle.kts` (`gitOutput()` helper + 3 `val`s en tête de fichier). Build local vérifié : versionCode=188, versionName="1.0.188-b95d44b-dirty".
- **Manque** : pas de test (la valeur dépend de l'environnement git, difficile à fixer dans un test unitaire). Acceptable car la logique est triviale et le smoke-test « build l'APK et lis le manifest » suffit.

### INV-ANDROID-111 [M] ✅ Les notifications portent l'icône de l'app, pas une icône Android générique — 2026-10-14
Toutes les notifications construites par l'app utilisent `R.drawable.ic_stat_alarm` : une silhouette monochrome de l'icône de l'app (cloche et poisson), comme l'impose Android pour les petites icônes. Les push FCM affichés par le système utilisent la même icône via `com.google.firebase.messaging.default_notification_icon`, avec la couleur `#00A2E5`.
- **Pourquoi** : demande du propriétaire le 2026-10-14. Avant, l'icône était `android.R.drawable.ic_dialog_alert`.
- **Couverture** : Espresso `AlarmResilienceTest::notification_du_service_utilise_l_icone_de_l_app`.

### INV-ANDROID-112 [H] ✅ Les heures de l'historique sont affichées dans le fuseau du téléphone — 2026-10-15
Le backend envoie des dates UTC sans suffixe (`2026-10-14T13:32:38`). `formatDate()` les lit en UTC, puis les affiche dans le fuseau du téléphone (`dd/MM HH:mm`), comme le fait déjà `computeDuration()`.
- **Pourquoi** : le contact sec du 2026-10-14 à 15:32:38 (Paris) était affiché « 13:32 » dans l'historique. Le collègue sur place pensait donc que l'alarme ne correspondait pas à l'incident. Écart de 2 h l'été, 1 h l'hiver.
- **Couverture** : Espresso `AlarmE2ETest::test33_historyShowsLocalTimeNotUtc` (fuseau Europe/Paris forcé dans le processus de test). RED sur le code d'origine.

### INV-ANDROID-110 [H] ✅ Icône de signal 4G du modem gateway dans la barre du dashboard — 2026-10-14
`DashboardActivity` affiche `R.id.modemSignal` (`SignalBarsView`, 4 barres) à droite du nom. L'icône est alimentée par `GET /api/system/modem-status` (INV-129 backend), lu à chaque cycle de polling (3 s) dans `AlarmPollingService.modemStatus`.
- `state = ok` : barres vertes (orange à 1 barre), pulsation lente.
- `state = no_network` : 4 barres rouges, pulsation rapide.
- `state = unknown`, ou aucune donnée : barres grises, sans animation. Si l'endpoint échoue (erreur HTTP, réseau), le dernier état connu est **oublié** : l'icône repasse à « inconnu » au lieu de rester verte sur un état périmé (#215).
- `contentDescription` : « Signal LTE du modem : 1/4 (-115.7 dBm) », « Modem sans réseau : SMS et appels de secours impossibles » ou « Signal du modem inconnu ».
- **Pourquoi** : le modem d'onsite-2 est resté sans réseau du 12/09 au 13/10 sans que personne ne le voie, soit un mois sans SMS ni appel de secours. Le propriétaire a demandé le 2026-10-13 une icône animée en temps réel dans l'app et le web.
- **Limite connue** : l'icône n'est rafraîchie que quand le polling tourne (astreinte, ou alarme en cours). Un utilisateur en veille voit l'état « inconnu ».
- **Couverture** : Espresso `AlarmE2ETest::test29_modemSignalShowsBarsAndDbm`, `::test30_modemWithoutNetworkIsFlagged`. Le RED a été prouvé en débranchant le `show()`. `::test32_modemStatusUnavailableExpiresLastKnownState` (RED avant le fix #215).

---

### INV-ANDROID-113 [H] ❌ RETIRÉ 2026-10-30 — APK « Alarme Murgat TEST » du cluster de test (créé 2026-10-22)
Le build type Gradle `clustertest` (app `com.alarm.critical.test` pointée sur `172.16.1.120/.121`), `src/clustertest/` et l'étape de release `alarme-murgat-TEST-*.apk` ont été supprimés.
- **Pourquoi** : le cluster de test n'existe plus — ces deux adresses sont désormais les nœuds de **prod** de Beaufort (alarm-1/alarm-2, node4/node5, cf INV-ANDROID-402). Une app nommée TEST qui joint la prod était dangereuse (décision du propriétaire 2026-10-30).
- **Ce qui reste vrai** : jamais de sélecteur de cluster dans l'app de prod ; l'app `release` n'embarque que des backends de prod.

---

### INV-ANDROID-114 [M] ✅ La personne de garde est repérée d'un coup d'œil : tableau de bord et écran « Équipe » (2026-11-24)
La personne **de garde** est l'utilisateur en **position 1** de la chaîne d'escalade : même règle que le web (INV-201) et qu'INV-ANDROID-102/606.
- **Écran « Équipe »** (admin, INV-ANDROID-011) : la carte de la personne de garde est **la première** ; les autres gardent leur ordre (par nom). Elle porte le badge texte **« DE GARDE »** (lu « De garde » par TalkBack) et elle est **mise en évidence** (fond vert foncé, bordure verte). Chaîne lue par `GET /api/config/escalation` (public) à chaque ouverture de l'écran.
- **Tableau de bord** (tout utilisateur) : dans la carte « Statut », une ligne avec le badge **« DE GARDE »** et le **nom** de la personne de garde, que ce soit soi ou un autre (TalkBack : « De garde : `<nom>` »). Nom lu par `GET /api/alarms/active/escalation` (étape de position 1, INV-136) à l'ouverture puis toutes les 10 s, avec l'historique : un changement de la chaîne s'y voit en 10 s au plus.
- **Pas de personne de garde** (chaîne vide, réponse en erreur, serveur injoignable) : aucun badge ni mise en évidence, ordre par nom, ligne du tableau de bord masquée, **aucun message d'erreur** (la liste de l'équipe s'affiche quand même).
- Le libellé « ACTUELLEMENT DE GARDE » (c'est soi, INV-ANDROID-102) et le badge « ESCALADE n°N » (INV-ANDROID-101) ne changent pas.
- Badge et couleurs du web : texte orange `#fb923c` sur orange très foncé `#431407` (contraste 6,9:1), bordure `#f97316` (orange, choix du propriétaire du 2026-11-24 : le vert se confondait avec la pastille « En ligne »).
- **Pourquoi** : demande du propriétaire du 2026-11-24 : « dans la liste d'utilisateur ainsi que homepage du tableau de bord il faut mieux identifier l'user qui est de garde », sur le web et dans l'app. L'écran « Équipe » ne disait pas qui est de garde ; le tableau de bord ne le disait qu'à la personne de garde elle-même.
- **Couverture** : Espresso `OncallHighlightTest` : `equipe_personne_de_garde_en_tete_badge_et_mise_en_evidence`, `equipe_sans_personne_de_garde_rien_en_evidence` (chaîne vide, HTTP 500), `tableau_de_bord_affiche_qui_est_de_garde`, `tableau_de_bord_sans_chaine_n_affiche_personne`.

## 3. Acquittement

### INV-ANDROID-200 [C] ⚠️ Bouton ACK visible UNIQUEMENT quand alarme active et user notifié
`dashboardAckButton.visibility=VISIBLE` ssi `alarm != null && alarm.status == "active" && !isAcknowledged`. Le backend filtre `/alarms/mine` sur les utilisateurs notifiés → si l'alarme n'apparaît pas, pas de bouton à afficher.
- **Pourquoi** : pas de bouton trompeur qui mènerait à un 403. L'UI reflète la possibilité réelle d'action.
- **Couverture** : test02 (VISIBLE), test01 (GONE sans alarme), test19 (GONE sur ack par autre user).

### INV-ANDROID-201 [C] ⚠️ ACK côté client = POST /api/alarms/{id}/ack avec le token bearer
`acknowledgeCurrentAlarm()` → `ApiProvider.service.acknowledgeAlarm("Bearer $token", alarm.id)`. La source de vérité est le backend (qui applique INV-031 côté serveur).
- **Couverture** : test03 assert `acknowledgeCalledWith == Pair(bearer, 42)`.

### INV-ANDROID-202 [C] ⚠️ ACK 2xx → sonnerie stop, bouton masqué, ArcTimer visible
Séquence garantie après `response.isSuccessful` :
1. `soundManager.stopAlarmSound()`
2. `isAcknowledged=true`, `acknowledgedAlarmId=alarm.id`
3. UI thread : bouton `GONE`, `ackStatusText="Acquittée"` VISIBLE, `ArcTimerView.setTime(1800, remaining)` VISIBLE.
- **Pourquoi** : feedback immédiat non-ambigu + arrêt de la pollution sonore.
- **Couverture** : test03 (présence de ackStatusText + ackRemainingTime).

### INV-ANDROID-203 [H] ⚠️ ArcTimer : texte central refl ète ack_remaining_seconds / 60
`setTime(max, remaining)` → `centerText = "${remaining/60} min"`. Arc vert proportionnel `360f * remainingSeconds / maxSeconds`, départ à `-90°` (12h).
- **Pourquoi** : feedback temps restant avant ré-activation.
- **Couverture** : test20 vérifie "30 min" puis "29 min" après poll avec `ack_remaining_seconds=1740`.

### INV-ANDROID-204 [M] ⚠️ ArcTimer change de couleur : vert > 30% > orange > 10% > rouge
Calcul `ratio = remainingSeconds / maxSeconds` :
- `ratio > 0.3` → vert `#22c55e`
- `ratio > 0.1` → orange `#f59e0b`
- sinon → rouge `#ef4444`
- **Pourquoi** : urgence visuelle à mesure que l'expiration approche.

### INV-ANDROID-205 [H] ⚠️ Alarme acquittée par un AUTRE user → statut "Acquittée par X", pas de sonnerie
Quand `alarm.status=="acknowledged" && !isAcknowledged` (nous n'avons pas déclenché l'ack) : UI montre `"Acquittée par $acknowledged_by_name"`, carte verte, sonnerie ARRÊTÉE, ArcTimer VISIBLE avec `ack_remaining_seconds`, bouton ACK GONE.
- **Pourquoi** : cumulative → tous les users notifiés voient l'ack. L'app ne doit pas continuer à sonner une alarme prise en charge.
- **Couverture** : test19.

### INV-ANDROID-206 [H] ⚠️ Nouvelle alarme (ID différent) après résolution → reset complet du state ACK
Quand `alarm != null && isAcknowledged && alarm.id != acknowledgedAlarmId` → `isAcknowledged=false`, `alarmGoneDuringAck=false`, `acknowledgedAlarmId=null`. Bouton ACK redevient VISIBLE, sonnerie redémarre, carte rouge.
- **Pourquoi** : chaque alarme est un incident distinct. Ne pas figer l'état "acquitté" entre incidents.
- **Couverture** : test21.

### INV-ANDROID-207 [H] ⚠️ Ré-activation après expiration d'ack → reset ACK local
Si le backend remet l'alarme en `status="active"` après expiry (INV-016 backend) et qu'on a son ID en `acknowledgedAlarmId` → reset du flag `isAcknowledged`. Bouton ACK redevient VISIBLE, sonnerie redémarre.
- **Pourquoi** : écho de INV-016 côté client. L'expiration d'ack côté backend doit re-déclencher l'UX alarme.
- **Couverture** : test11 (3 phases : active → ack → suspension → réactive).

### INV-ANDROID-208 [H] ⚠️ Alarme disparue pendant l'ack → pas de re-sonnerie si elle ne revient pas
Si `alarm == null && isAcknowledged` → `alarmGoneDuringAck=true`, carte passe calm, pas de sonnerie. Si elle revient ensuite avec le même ID, reset pour re-sonner. Sinon, reste calm.
- **Pourquoi** : alarme résolue côté backend pendant notre fenêtre d'ack → ne pas faire croire qu'il y a un nouvel incident.
- **Couverture** : test12.

---

## 4. Heartbeat et connexion

### INV-ANDROID-209 [C] ✅ Un acquittement réussi n'est jamais défait par une réponse de polling périmée — 2026-10-14
Après un `POST /alarms/{id}/ack` réussi, depuis le dashboard ou depuis `AlarmActivity`, `AlarmPollingService.onAckSucceeded()` remplace `currentAlarm` par l'alarme acquittée renvoyée par le serveur. Pendant `ACK_GRACE_MS` (15 s), un poll qui renvoie cette même alarme dans un autre état qu'`acknowledged` est ignoré (`withAckGrace`).
- **Pourquoi** : bug terrain 2026-10-14. Six alarmes ont été acquittées deux fois, à 1 à 3 s d'intervalle, entre le 13 et le 14/10. Jusqu'au poll suivant (3 s au plus), l'UI lisait la copie d'avant l'ack, encore `active`. Elle appliquait la règle « ack expiré » et refaisait sonner, ce qui obligeait à réacquitter. Une vraie réactivation n'arrive qu'après la suspension de 30 min (INV-003/016) : la fenêtre de 15 s ne masque rien de légitime.
- **Couverture** : Espresso `AlarmE2ETest::test31_ackNotUndoneByStalePollResponse` (RED 3 fois sur 3 sur le code d'origine, GREEN 3 fois sur 3).

### INV-ANDROID-210 [C] ✅ Alarme résolue → sonnerie coupée et écran d'alarme fermé, même téléphone verrouillé — 2026-10-21
Deux déclencheurs, l'un ou l'autre suffit :
1. **Push `alarm_resolved`** (INV-147) : `AlarmFirebaseService` → `AlarmWakeUpHandler.onAlarmResolvedPushReceived(alarmId)`, **sans réseau** : `currentAlarm` remis à `null` (sinon le tick 1 s du dashboard relancerait le son), sonnerie partagée arrêtée, notification plein écran (`ALARM_NOTIFICATION_ID`) annulée, `AlarmActivity` fermée si elle affiche cette alarme. Sans effet si `currentAlarm` est une **autre** alarme (push arrivé en retard). Une notification visible « Alarme resolue » est affichée (sinon FCM dégrade la priorité haute, cf INV-ANDROID-601).
2. **Poll sans alarme** : quand `getMyAlarms` ne renvoie plus rien, le service ferme `AlarmActivity` (`AlarmActivity.closeIfShowing()`) et annule la notification plein écran, en plus de couper le son qu'il a lancé.
`AlarmActivity.onDestroy` coupe la sonnerie : fermer l'écran suffit à faire taire celle qu'il a lancée.
- **Pourquoi** : prod 2026-10-21, alarme 886 résolue depuis le web. Téléphone de admin (Pixel 9a, verrouillé) : sonnerie continue jusqu'au déverrouillage et à l'ouverture de l'app — le seul canal de fin d'alarme était le poll, bloqué ou retardé en veille. Téléphone de timo : son coupé par le poll, mais `AlarmActivity` restait affichée — rien ne la fermait hormis l'acquittement ou le bouton retour au dashboard. Une notification plein écran restée affichée rouvrait en plus l'écran (et sa sonnerie) sur une alarme terminée.
- **Couverture** : Espresso `AlarmResolutionTest` (push de résolution ; poll sans alarme). Compilé, pas encore exécuté sur émulateur.

### INV-ANDROID-300 [C] ⚠️ Heartbeat envoyé toutes les 3s au POST /api/devices/heartbeat
`AlarmPollingService.startHeartbeat()` boucle `while (isActive) { heartbeat; delay(3000) }`.
- **Pourquoi** : le watchdog backend marque offline à 60s (INV-041 backend) → 3s laisse 20 tentatives avant de basculer offline.
- **Couverture** : test05, test06 (via IdlingResource sur 2 heartbeats).

### INV-ANDROID-301 [H] ⚠️ Indicateur de connexion à trois états
Champ **`systemStatus`** sur DashboardActivity, puce colorée + libellé, mis à jour
dans le tick 1 Hz d'`updateStatus()` :

| Condition | Libellé | Couleur |
|---|---|---|
| `isRunning && lastHeartbeatOk` | `● Connecte au serveur` | vert |
| `!isRunning && !is_oncall` | `● En attente` | orange |
| sinon | `● Deconnecte` | rouge |

- **Pourquoi** : feedback immédiat de l'état réseau. Le troisième état, « En attente »,
  traduit la décision produit « les non-astreinte ne maintiennent pas le foreground
  service, ils sont réveillés par push » (cf INV-ANDROID-600) : sans lui, un user hors
  astreinte voyait « Déconnecté » en permanence alors que tout va bien.
- **Révision 2026-10-12** : cet invariant décrivait un champ `connectionStatus`
  affichant les emoji ✅ / ❌. Ni le champ ni les emoji n'existent plus — le tableau de
  bord a été refondu (carte hero, ArcTimerView, tiroir) sans que le catalogue suive.
  Les tests test05/test06 référençaient donc un `R.id` disparu et **ne compilaient
  plus**. Ils assertent maintenant le libellé de `systemStatus`, ce qui conserve la
  substance de l'invariant (2xx → connecté, échec → déconnecté).
- **Couverture** : test05 (heartbeat OK → `Connecte`), test06 (heartbeat 500 →
  `Deconnecte`). L'état « En attente » n'est pas couvert.

### INV-ANDROID-302 [C] ❌ SUPERSEDED (2026-06-03) — remplacé par INV-ANDROID-308 (absence de SMS ping)

> **Pourquoi déprécié** : la détection "no network at all" via `NetworkAvailabilityMonitor` (INV-305) s'est avérée impossible à implémenter de façon fiable sur Android moderne (Crosscall Core-M6 / Android 15) — les APIs telephony.* sont redactées ou les callbacks ne tirent pas en mode avion. Le déclencheur business "l'opérateur est hors d'atteinte de tous les canaux" est désormais réalisé côté tél par l'absence de SMS `[ALARME-MURGAT-PING]` du backend dans les 5 min suivant la perte de heartbeat (cf INV-ANDROID-308 nouvelle version 2026-06-03). Le code Kotlin actuel reste en place comme fallback transitoire mais sera supprimé dans la même PR qui implémente INV-308 nouveau.

### INV-ANDROID-302-LEGACY [C] ⚠️ (legacy, à supprimer) Sonnerie locale armée uniquement si perte heartbeat > 2 min ET réseau totalement perdu
`heartbeatLossTimeoutMs = 120_000L` (configurable pour tests). Au-delà de ce délai depuis `heartbeatLostSince`, on évalue la connectivité réseau du téléphone (cf INV-ANDROID-305) :
- **réseau présent** (data 4G/Wi-Fi disponible **OU** signal cellulaire voix/SMS disponible) → `heartbeatLostAlarm` reste `false`. Le bandeau visuel "Serveur injoignable" reste affiché via `heartbeatLostSince` (cf INV-ANDROID-104), mais **aucune sonnerie locale** n'est démarrée.
- **réseau totalement perdu** (ni data **ni** signal cellulaire) → `heartbeatLostAlarm = true`, `connectionLostSoundManager.startAlarmSound()` démarre.
Le drapeau retombe à `false` dès que (a) un heartbeat repasse 2xx (cf INV-ANDROID-303), **OU** (b) l'un des deux canaux réseau redevient disponible — auquel cas le téléphone est à nouveau joignable par le système d'astreinte (SMS via gateway ou push différé) et la sonnerie n'a plus de raison d'être.
- **Pourquoi** : la sonnerie locale a pour seul but de signaler à l'opérateur **qu'il est lui-même hors de portée de tous les canaux** et doit donc bouger pour retrouver du réseau. Si le téléphone a du SMS ou de la data, le système peut le joindre d'une manière ou d'une autre (SMS gateway, push différé quand connexion revient) — la sonnerie est anxiogène et inutile. Cas typiques de faux positifs aujourd'hui : backend en panne courte, maintenance planifiée, tunnel/changement Wi-Fi avec rétablissement < 10 min. Ces cas restent visibles par le bandeau, sans réveiller l'opérateur.
- **Statut** : code implémenté 2026-05-27 — `AlarmPollingService.onHeartbeatFail()` consulte `NetworkAvailabilityMonitor.isNoNetwork` (cf INV-305) avant d'armer `heartbeatLostAlarm`. Si le réseau revient (data OU cellular) alors que heartbeat reste perdu, le drapeau retombe au tick suivant — la sonnerie s'arrête sans attendre un heartbeat 2xx.
- **Couverture à compléter** : test09 (aujourd'hui : heartbeat lost ⇒ bandeau, ne vérifie pas la sonnerie) doit devenir 3 tests Espresso (à ajouter dans une PR follow-up — nécessite injection d'un `FakeNetworkMonitor` ou utilisation de `NetworkAvailabilityMonitor._setStatesForTest`) :
  - `test_heartbeat_lost_with_network_no_local_alarm` : heartbeat down + data OU cellular up → bandeau VISIBLE mais `connectionLostSoundManager.isPlaying == false`.
  - `test_heartbeat_lost_and_no_network_triggers_local_alarm` : heartbeat down + data DOWN + cellular DOWN → sonnerie démarre.
  - `test_local_alarm_stops_when_network_returns` : à partir du cas précédent, restaurer data OU cellular → sonnerie s'arrête immédiatement, sans attendre un heartbeat 2xx.
- **Dépendance** : INV-ANDROID-305 (définition formelle de "no network at all") et INV-ANDROID-007 (canal sonore réutilisé tel quel — seule la condition d'armement change).

### INV-ANDROID-303 [H] ⚠️ Heartbeat qui revient avant timeout → reset complet, pas d'alerte
Un `heartbeat.isSuccessful` reset l'intégralité de l'état "épisode hors connexion" :
- `heartbeatLostSince = 0L`
- `heartbeatLostAlarm = false`
- `heartbeatLostVisual = false`
- `lastPingReceivedElapsedMs = 0L` (cf INV-ANDROID-308 nouvelle version 2026-06-03)
- `snoozeCount = 0`, `snoozeUntilElapsedMs = 0L` (cf INV-ANDROID-307)

Pas d'alerte si glitch réseau passager.
- **Pourquoi** : éviter les faux positifs sur passage sous tunnel / changement wifi/4G.
- **Couverture** : test10.

### INV-ANDROID-304 [M] ⚠️ Heartbeat 503 (replica) → flag needsUrlSwitch au poll suivant
Cas spécial : `response.code() == 503` signifie "backend est un replica, pas le primary". Le heartbeat set `needsUrlSwitch=true` (volatile) — le poll suivant détecte le flag et fait `switchToNextUrl()` + delay 4s pour laisser le heartbeat revalider.
- **Pourquoi** : suivre automatiquement le primary après failover Patroni côté backend. Le heartbeat ne doit PAS lui-même switcher (il suit passivement l'URL courante).
- **Complément backend 2026-06-17 (cf INV-043 révisé)** : ce mécanisme de rotation est désormais surtout un filet de secours. Côté backend, **tout** nœud replica forwarde le heartbeat au leader (via WG) et renvoie 200 — sur tous les nœuds, pas seulement le cloud (résilience : si le cloud tombe et qu'un onsite devient le point d'entrée externe, il relaie aussi). Donc en pratique l'app ne voit quasiment plus de 503 sur le heartbeat : elle reçoit un 200 (direct si elle a tapé le leader, proxifié sinon). Le `needsUrlSwitch`/rotation ne se déclenche plus que dans le cas résiduel « le nœud tapé est carrément down (connexion refusée) » ou « aucun leader joignable → 503 » (panne cluster réelle).
- **Manque** : test Espresso dédié au scénario 503 heartbeat (test22 couvre les 503 polling, pas heartbeat).

### INV-ANDROID-305 [C] ❌ SUPERSEDED (2026-06-03) — détection "no network at all" abandonnée

> **Pourquoi déprécié** : APIs Android telephony.* (ServiceState, callback ServiceStateListener, polling serviceState) inutilisables sur ROMs modernes (Crosscall Android 15 : callback jamais tiré, état figé même en mode avion). Le test concret de joignabilité opérationnelle se fait désormais via la réception périodique de SMS `[ALARME-MURGAT-PING]` du backend (cf INV-ANDROID-308 nouvelle version 2026-06-03). Le code `NetworkAvailabilityMonitor.kt` reste en place comme fallback transitoire (utilisé par INV-302-LEGACY) mais sera supprimé dans la PR INV-308.

### INV-ANDROID-305-LEGACY [C] ⚠️ (legacy, à supprimer) Détection "réseau totalement perdu" = ni data ni signal cellulaire
Le téléphone est considéré "sans aucun réseau" si **les deux** conditions sont vraies simultanément :
1. **Pas de data utilisable** : `ConnectivityManager.getActiveNetwork()` retourne `null`, **ou** le `NetworkCapabilities` du réseau actif ne contient pas `NET_CAPABILITY_INTERNET` + `NET_CAPABILITY_VALIDATED`. Couvre Wi-Fi et mobile data.
2. **Pas de signal cellulaire voix/SMS** : `TelephonyManager.getServiceState().getState() != STATE_IN_SERVICE` (ou équivalent multi-SIM via `getServiceStateForSubscriber` ≥ API 30). Couvre la capacité du téléphone à envoyer/recevoir un SMS et à passer/recevoir un appel.

État évalué de façon réactive via :
- `ConnectivityManager.registerDefaultNetworkCallback()` pour data (events `onAvailable` / `onLost`).
- `TelephonyManager.registerTelephonyCallback(ServiceStateListener)` (API 31+) ou `listen(PhoneStateListener.LISTEN_SERVICE_STATE)` (legacy) pour cellulaire.
- Pas de polling périodique : on s'abonne aux callbacks au démarrage de `AlarmPollingService` et on les libère au stop.

Permissions nécessaires (déjà au manifest pour la plupart) : `ACCESS_NETWORK_STATE` (data), `READE_PHONE_STATE` (cellular service state — à ajouter si absent, runtime perm sur Android 6+).

- **Pourquoi** : c'est l'unique signal exploitable pour distinguer "le backend est inatteignable mais je peux être joint autrement" de "je suis dans un trou réseau total". Cf INV-ANDROID-302 pour l'usage.
- **Edge cases attendus** :
  - Mode avion → les 2 conditions deviennent vraies en quelques secondes → no-network = true.
  - Wi-Fi connecté sans Internet (captive portal non validé) → `NET_CAPABILITY_VALIDATED` absent → data considérée indisponible. Si cellular aussi down → no-network = true. Correct : le téléphone n'est effectivement joignable par rien.
  - Tunnel court (< 10 s) → callbacks bouncent ; tant qu'on n'arme pas la sonnerie avant 2 min de heartbeat lost (INV-302), pas de faux positif.
- **Statut** : code implémenté 2026-05-27 — singleton `util/NetworkAvailabilityMonitor.kt` initialisé par `AlarmPollingService.onCreate()` et libéré dans `onDestroy()`. `READ_PHONE_STATE` demandée au runtime dans `MainActivity.onCreate` ; refus → fail open conservateur (`cellularInService = true`, donc INV-302 ne s'armera jamais sans cette perm).
- **Couverture à créer** (PR follow-up) :
  - `test_no_network_when_airplane_mode` : activer mode avion via `UiAutomation.executeShellCommand("cmd connectivity airplane-mode enable")` → state lu doit être `noNetwork = true` sous 5 s.
  - `test_data_only_loss_is_not_no_network` : couper data, garder cellular → `noNetwork = false`.
  - `test_cellular_only_loss_is_not_no_network` : couper cellular (retirer SIM côté émulateur ou forcer via `cmd phone`), garder Wi-Fi → `noNetwork = false`.

### INV-ANDROID-306 [H] ❌ SUPERSEDED (2026-06-03) — countdown pré-sonnerie INV-302 sans objet

> **Pourquoi déprécié** : la sonnerie INV-302 elle-même est déprécié (cf ci-dessus), donc le countdown pré-sonnerie n'a plus de cible. Avec la nouvelle INV-ANDROID-308 (absence SMS pendant 5 min), un countdown équivalent serait techniquement possible (compteur de la fenêtre 5 min après `heartbeatLostSince`) mais n'est PAS spécifié dans cette V1 — l'UX préfère un déclenchement direct sans préavis (l'opérateur de garde est censé être vigilant). À reconsidérer si retour terrain l'indique.

### INV-ANDROID-306-LEGACY [H] ⚠️ (legacy, à supprimer) Countdown graphique pré-sonnerie (fenêtre 2 min vers INV-302)
Quand `heartbeatLostSince > 0L` ET `NetworkAvailabilityMonitor.isNoNetwork == true` ET `heartbeatLostAlarm == false` (= heartbeat tombé, réseau totalement perdu, mais on est encore dans la fenêtre 2 min avant que la sonnerie INV-302 ne tape), `DashboardActivity` affiche dans le bandeau "Connexion perdue" :
- un `ArcTimerView` (composant déjà utilisé pour le countdown ack, cf INV-ANDROID-203) initialisé avec `setTime(120, remainingSec)` — l'arc se vide en sens horaire.
- un label texte "Aucun réseau — la sonnerie va se déclencher dans : Xm Ys", remis à jour à 1 Hz par la boucle `statusUpdateJob`.
- aucune sonnerie locale tant que le seuil 2 min n'est pas atteint.

Dès que le réseau revient (data OU cellular) ou que le heartbeat repasse 2xx, le countdown disparaît instantanément (le bandeau bascule sur l'état INV-ANDROID-104 "Serveur injoignable" sans son, ou se masque complètement).

- **Pourquoi** : prévenir l'opérateur quelques dizaines de secondes avant que sa sonnerie hors-connexion ne le réveille, pour lui laisser le temps de retrouver une zone couverte ou d'anticiper l'inconvénient. Évite l'effet "alarme brutale sans préavis" quand on entre dans un trou réseau.
- **Statut** : code implémenté 2026-05-29 — `DashboardActivity` branche le countdown dans la même boucle qui pilote les drapeaux INV-302/104, layout `activity_dashboard.xml` ajoute `connectionLostArcTimer` + `connectionLostCountdownLabel` dans le bandeau existant.
- **Couverture à créer** (PR follow-up) :
  - `test_arc_visible_when_heartbeat_lost_and_no_network` : forcer `heartbeatLostSince = elapsedRealtime - 30s` + `NetworkAvailabilityMonitor._setStatesForTest(false, false)` → ArcTimerView VISIBLE, label "1m 30s" (avec tolérance).
  - `test_arc_disappears_when_network_returns` : à partir du cas précédent, `_setStatesForTest(true, true)` → ArcTimerView GONE au prochain tick.

### INV-ANDROID-307 [H] ⚠️ Snooze 5 min de la sonnerie locale (max 3 par épisode)
Quand la sonnerie INV-ANDROID-308 est active (`heartbeatLostAlarm == true`), un bouton "Faire taire 5 min (N restants)" est visible **uniquement si `snoozeCount < LOCAL_ALARM_SNOOZE_MAX_COUNT` (= 3)**. Au clic :
- `AlarmPollingService.snoozeLocalAlarm()` est appelée. Elle incrémente `snoozeCount`, arme `snoozeUntilElapsedMs = now + 5 min`, et set `heartbeatLostAlarm = false`.
- La sonnerie s'arrête immédiatement (`connectionLostSoundManager?.stopAlarmSound()`).
- Le bandeau reste visible avec un countdown 5 min (composant `ArcTimerView` partagé avec INV-203) et le texte "Sonnerie en sourdine — reprise prévue dans : Xm Ys".

À l'expiration du snooze, le prochain tick de `onHeartbeatFail` ré-arme `heartbeatLostAlarm` (= sonnerie redémarre) **si les conditions INV-308 sont encore vraies** (heartbeat HTTP toujours KO ET aucun SMS PING reçu après `heartbeatLostSince`). Si un heartbeat 2xx ou un SMS PING est arrivé pendant le snooze, l'épisode est désamorcé et la sonnerie ne repart pas.

Le compteur `snoozeCount` se reset à 0 **uniquement** quand un heartbeat revient 2xx (= fin d'épisode). Tant que l'épisode dure, l'opérateur peut snoozer 3 fois maximum (3 × 5 min = 15 min de répit total), après quoi le bouton disparaît et la sonnerie reste active jusqu'à action externe (retour réseau ou logout).

- **Pourquoi** : laisser à l'opérateur d'astreinte un répit court pour gérer la situation (déplacement, recherche de réseau) sans pour autant lui permettre de mettre indéfiniment son téléphone en silencieux — l'astreinte critique exige qu'il reste joignable au-delà de 15 min cumulées de snooze.
- **Statut** : code implémenté 2026-05-29 — vars `snoozeUntilElapsedMs` / `snoozeCount` dans le companion de `AlarmPollingService`, méthode `snoozeLocalAlarm()` qui renforce le quota, `onHeartbeatFail` consulte `isLocalAlarmSnoozed()` avant d'armer la sonnerie, reset dans la branche heartbeat 2xx.
- **Couverture à créer** (PR follow-up) :
  - `test_snooze_silences_alarm_5min` : armer sonnerie, cliquer snooze → `MediaPlayer.isPlaying() == false`, label "Sonnerie en sourdine".
  - `test_snooze_quota_3_times_then_button_gone` : 3 snoozes consécutifs → 4e affichage du bandeau : bouton GONE.
  - `test_snooze_resets_on_heartbeat_2xx` : armer sonnerie, snoozer, heartbeat OK → `snoozeCount == 0`, `snoozeUntilElapsedMs == 0`. Un futur épisode rouvre 3 snoozes.
- **Dépendance** : INV-ANDROID-308 (la sonnerie qu'on snooze, nouvelle version absence-de-SMS depuis 2026-06-03). Anciennement dépendait d'INV-302 et INV-306 (legacy).

### INV-ANDROID-308 [C] 🐛 Sonnerie locale "hors connexion" : **absence** de SMS du backend pendant que le heartbeat HTTP est KO (canon, 2026-06-03)

**Refonte 2026-06-03** : la version précédente (SMS WAKE déclenché par réception, mergée par #153) était logiquement morte-née (cf "Pourquoi le pivot" ci-dessous). Le déclencheur est **inversé** : la sonnerie part quand l'app **ne reçoit PAS** un SMS du backend dans une fenêtre de 5 min suivant la perte de heartbeat. Cette spec annule et remplace INV-308 #153.

**Machine d'état métier** :

| État | Côté tél | Action |
|---|---|---|
| Heartbeat HTTP 2xx récent (< 3 s, cf INV-ANDROID-300) | rien à surveiller | silence |
| Heartbeat HTTP perdu (≥ 1 échec depuis dernier 2xx) **+** SMS `[ALARME-MURGAT-PING]` reçu **après** `heartbeatLostSince` dans la fenêtre 5 min | preuve que le canal SMS marche → l'opérateur est joignable autrement, le système peut le contacter | bandeau info uniquement (cf INV-ANDROID-104 réutilisé), pas de son |
| Heartbeat HTTP perdu **+** aucun SMS `[ALARME-MURGAT-PING]` reçu dans les 5 min suivant `heartbeatLostSince` | les deux canaux sont morts (Internet ET SMS) → vraie isolation | **sonnerie locale armée**, bouton snooze visible (cf INV-ANDROID-307) |
| Heartbeat HTTP repasse 2xx | fin d'épisode | reset complet — `heartbeatLostSince=0`, `lastPingReceivedElapsedMs=0`, sonnerie stop, `snoozeCount=0` |

**Mécanisme détaillé** :
1. Le tél maintient une variable `lastPingReceivedElapsedMs: Long` (timestamp `SystemClock.elapsedRealtime()` du dernier SMS ping reçu, `0L` à l'init).
2. Un `BroadcastReceiver` static (manifest, perm `RECEIVE_SMS`) écoute `SMS_RECEIVED`. Quand un SMS matche le préfixe exact `[ALARME-MURGAT-PING]`, set `lastPingReceivedElapsedMs = elapsedRealtime()`. Pas de son déclenché ici.
3. Dans `AlarmPollingService.onHeartbeatFail` (déjà existant), au moment où `heartbeatLostSince > 0L` et `elapsed >= 5*60_000ms`, on évalue : `lastPingReceivedElapsedMs >= heartbeatLostSince` ?
   - Si **oui** (au moins un ping ≥ depuis la perte) → `heartbeatLostVisual = true` (bandeau info, cf INV-ANDROID-104), pas de sonnerie.
   - Si **non** (aucun ping depuis la perte de heartbeat) → `heartbeatLostAlarm = true` (sonnerie armée).
4. Snooze : inchangé (INV-ANDROID-307, 5 min × 3 max).
5. Reset au heartbeat 2xx : `heartbeatLostSince=0`, `lastPingReceivedElapsedMs=0`, `heartbeatLostAlarm=false`, `heartbeatLostVisual=false`, `snoozeCount=0`.

**Pourquoi le pivot (vs INV-308 #153 sens inverse)** :

La version précédente (sonner quand on **reçoit** le SMS WAKE) était logiquement circulaire : si le tél peut recevoir un SMS, c'est qu'il est joignable par SMS — donc la sonnerie d'avertissement préventive est inutile (le canal SMS d'alarmes métier INV-060 marche aussi). Si le tél ne peut pas recevoir, le SMS WAKE n'arrive pas non plus → pas de sonnerie. Aucun cas business ne justifiait cette logique.

Le pivot 2026-06-03 inverse le déclencheur : la sonnerie part sur **absence** de SMS, ce qui correspond à la situation business réelle « j'ai perdu mon heartbeat HTTP **et** je ne reçois plus de SMS du backend → je suis vraiment isolé ».

**Coordination requise avec le backend (cf nouveau INV-067 dans tests/INVARIANTS.md §6)** :

Dès qu'un opérateur d'astreinte (pos 1 chaîne) a un heartbeat HTTP > 30 s (≈ 1 cycle de watchdog INV-041 backend), le backend envoie immédiatement 1 SMS `[ALARME-MURGAT-PING] $timestamp` via la gateway SIM7600 au numéro du téléphone, et continue à en envoyer toutes les 2 min tant que le heartbeat reste KO. But : laisser au tél au moins 1 SMS qui arrive dans la fenêtre de 5 min après `heartbeatLostSince` côté client (marge de 2 min pour le routage SMSC).

**Permissions Android requises** :
- `RECEIVE_SMS` (runtime, dangerous) — demandée au login dans `MainActivity`. Si refusée, l'app ne peut pas confirmer la réception de pings → tombera systématiquement dans le cas sonnerie au moindre heartbeat KO. Onboarding doit expliquer cette dépendance.
- `BROADCAST_SMS` sur le receiver (manifest) — empêche un broadcast forgé par une app tierce malveillante.

**Format SMS attendu côté backend** :
```
[ALARME-MURGAT-PING] $iso_timestamp
```
Préfixe exact, pas de variation. Le timestamp est purement informatif (audit visible côté app Messages standard). Pas de signature en V1 — le préfixe seul est statistiquement suffisant pour éviter les faux positifs (un SMS tiers contenant cette chaîne exacte = probabilité quasi-nulle).

**Cas particuliers et coexistence métier** :
- **Tone Android sur réception SMS** : le tél d'astreinte fera son « ding » + vibration standard à chaque ping reçu (cf décision V1 du 2026-06-02). C'est même utile : feedback positif « le système me parle, tout va bien ». Setup manuel possible côté tél pour mute le contact gateway si trop intrusif (cf option (2) discutée le 2026-06-02).
- **SMS d'alarme métier (INV-060)** : ils ne matchent **pas** le préfixe `[ALARME-MURGAT-PING]`. Ils sont traités par leur propre logique (notif + sonnerie d'alarme normale, cf INV-ANDROID-001/002). Aucune interférence avec la mécanique INV-308.
- **Premier login de l'app** : `lastPingReceivedElapsedMs = elapsedRealtime()` au démarrage du service polling. Donne 5 min de grâce avant la 1re possibilité de sonnerie.
- **Backend en panne (gateway down)** : aucun ping ne sort → après 5 min de heartbeat KO, le tél sonne. Faux positif acceptable (signal correct « le système ne me parle plus »), absorbé par le snooze INV-307.

**Statut** : **🐛 spec à implémenter**. Le code mergé en PR #153 (sens inverse, "SMS WAKE on reception") a été **retiré** dans la même PR que cette spec (cf revert ci-après) — le code Android est revenu à l'état pré-#153, basé sur les heuristiques INV-302-LEGACY / INV-305-LEGACY. À implémenter à partir de cet état clean :
- Nouveau `SmsPingReceiver` (BroadcastReceiver static, manifest, perm `RECEIVE_SMS`) matche `[ALARME-MURGAT-PING]` et set `lastPingReceivedElapsedMs`.
- Nouvelle variable `lastPingReceivedElapsedMs: Long` dans `AlarmPollingService` (resettée sur heartbeat 2xx, cf INV-303).
- `AlarmPollingService.onHeartbeatFail()` : remplacer la consultation de `NetworkAvailabilityMonitor.isNoNetwork` (INV-302-LEGACY) par `lastPingReceivedElapsedMs < heartbeatLostSince` (INV-308). Timer de la fenêtre 5 min au lieu de 2 min.
- `DashboardActivity` : la branche bandeau existante (cas `INV302_SONNERIE` / `INV104_VISUAL_ONLY`) reste, mais les textes sont ajustés pour refléter le nouveau déclencheur (cf INV-104 révisée).
- `NetworkAvailabilityMonitor.kt` (singleton legacy INV-305) et son init dans `AlarmPollingService` : à supprimer dans la même PR que l'implémentation INV-308 (ne sera plus consulté nulle part).
- Catalogue : INV-302/305/306 (déjà ❌ SUPERSEDED dans cette PR doc) peuvent voir leurs corps LEGACY retirés une fois INV-308 implémenté + validé prod.

**Tests à créer** (PR d'implémentation) :
- `test_no_ping_after_heartbeat_lost_5min_arms_alarm` : forcer heartbeatLost depuis 5 min, aucun ping → `heartbeatLostAlarm == true`.
- `test_ping_received_within_5min_after_lost_does_not_arm_alarm` : heartbeat KO, simuler SMS `[ALARME-MURGAT-PING]` à T+3 min → bandeau visible mais `heartbeatLostAlarm == false`.
- `test_ping_received_before_heartbeat_lost_does_not_count` : SMS ping à T-1 min, puis heartbeat KO à T0, attendre 5 min sans nouveau ping → la sonnerie s'arme (les pings antérieurs à `heartbeatLostSince` ne comptent pas).
- `test_heartbeat_2xx_resets_everything` : armer, snoozer, heartbeat OK → tous les drapeaux à zéro.
- `test_snooze_quota_inchange` : snooze 3 fois → bouton GONE.

**Dépendances** :
- Backend : nouveau INV-067 [C] "envoi SMS ping pour pos 1 en heartbeat KO" (cf tests/INVARIANTS.md §6 ci-dessous). Sans cet invariant côté backend, l'app sonnera systématiquement au moindre heartbeat KO.
- Gateway SIM7600 : capable d'envoyer (cf INV-060/061/062 réutilisés). Aucune modif.
- INV-ANDROID-007 (canal sonore) : réutilisé tel quel.
- INV-ANDROID-104 (bandeau visuel) : réutilisé pour le cas "ping reçu, pas de sonnerie".
- INV-ANDROID-300 (heartbeat 3s) : inchangé, pilote la perte heartbeat.
- INV-ANDROID-303 (heartbeat 2xx reset) : étendu pour aussi reset `lastPingReceivedElapsedMs` et le snooze SMS.
- INV-ANDROID-307 (snooze 5 min × 3) : inchangé, applique sur la sonnerie de cette nouvelle INV-308.

---

### INV-ANDROID-309 [C] ✅ Veille (Doze) sur Wi-Fi : CPU et Wi-Fi maintenus éveillés pendant la surveillance — 2026-10-14
Tant que `AlarmPollingService` tourne, il tient un `PARTIAL_WAKE_LOCK` et un `WifiLock` (`FULL_LOW_LATENCY`, ou `FULL_HIGH_PERF` avant l'API 29). Le dashboard demande **une fois** l'exemption d'optimisation de batterie (`ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`, pref `battery_optimization_asked`).
- **Pourquoi** : bug terrain 2026-10-14. En veille sur Wi-Fi, Doze retardait les heartbeats (toutes les 3 s) au-delà du délai serveur de 60 s (`watchdog_timeout_seconds`, gardé à 60 s par décision du propriétaire). Le 13/10, timo a ainsi alterné une vingtaine de fois entre hors ligne et en ligne. Le surcoût batterie est accepté par le propriétaire le 2026-10-14.
- **Couverture** : Espresso `AlarmResilienceTest::service_garde_le_cpu_et_le_wifi_eveilles`. Le dialogue système n'est pas testé, car il ouvre une activité système.

---

## 5. Failover backend

### INV-ANDROID-400 [C] ⚠️ 3 échecs consécutifs de polling → switchToNextUrl()
`ApiClient.consecutiveFailures >= 3` dans `onPollFailure` → `switchToNextUrl()`. Seul le polling incrémente ce compteur (pas le heartbeat).
- **Pourquoi** : rotation automatique vers le noeud sain en cas de panne primary. Pas trop tôt (1 échec = glitch réseau) ni trop tard (10 échecs = 30s d'alarmes manquées).
- **Couverture** : test22 (3 × 503 → currentUrlIndex passe de 0 à 1).

### INV-ANDROID-401 [C] ⚠️ switchToNextUrl() reset compteur + purge connexions idle
Dans `ApiClient.switchToNextUrl()` : `consecutiveFailures=0`, `connectionPool.evictAll()`.
- **Pourquoi** : éviter les `Connection reset` sur sockets obsolètes vers l'ancienne URL (caché par OkHttp pool).

### INV-ANDROID-402 [H] ⚠️ Rotation circulaire sur la liste `BACKEND_URLS` : `(currentUrlIndex + 1) % BACKEND_URLS.size` — révisé 2026-12-15 (état du jour du déménagement)
`ApiClient.BACKEND_URLS` = `BuildConfig.BACKEND_URLS` (une chaîne séparée par des virgules dans `build.gradle.kts`) découpée au démarrage. En `release`, **6 URL** dans cet ordre d'essai :
1. **façade `https://alarme.charlesmurgat.com/`** : n'importe quel nœud sain du cluster, derrière le VPS façade (INV-199) ;
2. cloud OVH `http://51.210.105.102:8000/` (node3, en direct) ;
3. LAN Izeron `192.168.1.120` / `.121` (alarm-2/-4, node5/node7, voteurs etcd à Izeron depuis le jour du déménagement, INV-090 ; IP décidées par le propriétaire le 2026-11-30, machines le 2026-12-15) ;
4. LAN Beaufort `172.16.1.118` / `.120` (alarm-1/-3, node4/node6, non votants, restent à Beaufort).

Retirées le jour du déménagement : `192.168.1.50` / `.51` (onsite-1/-2, node1/node2, débranchés) et `172.16.1.119` / `.121` (alarm-2/-4 tant qu'ils étaient à Beaufort). La liste part dans la PR du jour du déménagement (#299) et n'atteint les téléphones qu'avec la release qui suit sa fusion (mise à jour intégrée, INV-ANDROID-705) ; d'ici là, l'APK en service joint la façade et NODE3, sans secours LAN à Izeron. En `debug` : `10.0.2.2:8000/8001/8002`, **inchangé** (cluster de dev local de l'émulateur ; une app de test ne joint jamais la prod, cf. INV-ANDROID-113). Après la dernière URL, la rotation revient à l'index 0. Aucun code ne suppose 3 URL : les boucles de recherche (login INV-ANDROID-405, `findPrimaryUrl`) itèrent sur `BACKEND_URLS.size`. HTTPS ne demande rien à `network_security_config.xml` : il ne règle que le trafic en clair, et le certificat Let's Encrypt est reconnu par les autorités du système (minSdk 26).
- **Pourquoi** : décision du propriétaire du **2026-11-24**, qui renverse « pas de façade OVH » du 2026-10-30 : un seul domaine, servi 24 h/24 par n'importe quel nœud, « pareil depuis l'app et l'apk ». Révisé le **2026-11-30** pour l'état final du déménagement (« les ip d'alarme-3 et 4 sont .120 et .121 ») : onsite-1/-2 n'existent plus. Révisé le **2026-12-15** (disposition finale : alarm-3 reste à Beaufort, alarm-2 et alarm-4 déménagent) : `192.168.1.120` / `.121` sont alarm-2 / alarm-4 à Izeron ; Beaufort garde alarm-1 (`.118`) et alarm-3 (`.120`).
  - **Façade en tête** : en 4G comme sur un LAN, elle répond tant qu'un nœud est sain (Izeron, Beaufort ou OVH).
  - **NODE3 en direct ensuite** : le secours quand le VPS façade est en panne.
  - **LAN en dernier** : un téléphone sur le LAN d'un site joint ses nœuds locaux quand Internet est coupé. Izeron avant Beaufort : Izeron porte deux des trois voteurs etcd et garde le leader sans OVH (INV-090), Beaufort n'a que des non votants.
  - Un 503 relayé par la façade (le nœud servi ne voit aucun leader, INV-043) fait basculer comme un replica (INV-ANDROID-304), donc vers NODE3 en direct.
  - Si tout est injoignable, l'app continue de tourner sur la liste.
- **Coût d'une URL morte** : 3 polls espacés de 3 s (INV-ANDROID-400) → ≤ 9 s si la connexion est refusée ou le nom introuvable, ≤ 18 s si elle expire (connect timeout 3 s, cas d'une IP LAN vue depuis la 4G).
- **Compromis accepté** :
  - en 4G, la façade et NODE3 répondent. Façade seule en panne : ≤ 18 s avant NODE3. Façade et NODE3 en panne : l'app parcourt les 4 URL LAN mortes (≈ 36 s, jusqu'à ≈ 72 s sur timeout) avant de réessayer la façade (avant le 2026-11-30 : 6 URL LAN, ≈ 54 s à ≈ 108 s) ;
  - sur le LAN d'Izeron sans Internet : façade et NODE3 coûtent ≤ 36 s avant alarm-2 ;
  - sur le LAN de Beaufort sans Internet : façade, NODE3 et les 2 URL d'Izeron coûtent ≤ 72 s avant alarm-1 (inchangé) ;
  - un tour complet (6 URL, ≤ 108 s ; 8 URL et ≤ 144 s avant le 2026-11-30) reste très en dessous des 5 min de la sonnerie « hors connexion » (INV-ANDROID-308).
- **Couverture** :
  - test22 (3 × 503 → index 0 → 1) ;
  - test34 (liste = entrées de `BuildConfig.BACKEND_URLS`, retour à 0 après la dernière). Espresso tourne sur `debug` et ne voit pas la liste `release` ;
  - unit `tests/unit/test_android_backend_urls.py` (lit `build.gradle.kts`) : liste `release` = façade en HTTPS, puis NODE3 en direct, puis Izeron (192.168.1.120/.121, alarm-2/-4), puis Beaufort (172.16.1.118/.120, alarm-1/-3), aucune URL d'onsite-1/-2 ni d'alarm-2/-4 à Beaufort (172.16.1.119/.121) ; liste `debug` inchangée ; notes de la release GitHub (`android-release.yml`) = même liste, même ordre.

### INV-ANDROID-403 [M] ⚠️ Succès 2xx (poll ou heartbeat) → consecutiveFailures reset à 0
Le compteur se remet à 0 dès qu'un appel réussit. Un pattern `fail fail success fail fail` ne déclenche pas switch.

### INV-ANDROID-404 [M] ❌ Reset index URL à 0 au démarrage de l'app (MainActivity.onCreate)
`ApiClient.currentUrlIndex = 0; consecutiveFailures = 0` au `onCreate` de MainActivity.
- **Pourquoi** : redémarrer "frais" à chaque lancement, même si la session précédente avait basculé.
- **Manque** : aucun test ne vérifie ce reset (test22 reset manuellement dans le @Test).

### INV-ANDROID-405 [M] ⚠️ Login tente toutes les URLs de `BACKEND_URLS` avant d'abandonner
MainActivity : si le 1er login échoue, boucle `for (i in 0 until BACKEND_URLS.size) { switchToNextUrl(); login(); break if success }` — un tour complet de la liste (6 URL en release, cf INV-ANDROID-402), l'index revient donc à 0 si tout échoue.
- **Pourquoi** : cluster peut être partiellement down au moment du login. L'utilisateur ne doit pas avoir à taper manuellement sur "réessayer".

---

## 6. Auth et session

### INV-ANDROID-500 [C] ⚠️ Token stocké en SharedPreferences `alarm_prefs`
Clés : `token`, `user_name`, `user_id`, `is_oncall`, `escalation_position`, `device_token`, `started_by_fcm`.
- **Pourquoi** : persistance entre lancements app.
- **Sécurité** : SharedPreferences n'est PAS chiffré par défaut. Threat model : si le device est compromis (root), le token est accessible. Acceptable car le risque est avant tout l'alarme manquée, pas la fuite du token (qui expire et peut être révoqué côté backend).

### INV-ANDROID-501 [C] ⚠️ Login pré-rempli UNIQUEMENT en BuildConfig.DEBUG
MainActivity : `if (BuildConfig.DEBUG) { nameInput.setText("user1"); passwordInput.setText("user123") }`. En release, les champs sont vides.
- **Pourquoi** : confort dev ; interdit de committer des credentials actifs dans un APK release.

### INV-ANDROID-502 [C] ⚠️ Logout = clear prefs + stop services + retour MainActivity
`performLogout()` : (1) appel asynchrone à `deleteFcmToken`, (2) `prefs.edit().clear().apply()`, (3) `stopPollingService()`, (4) `soundManager.stopAlarmSound()` + `connectionLostSoundManager.stopAlarmSound()`, (5) `startActivity(MainActivity)`, `finish()`.
- **Pourquoi** : nettoyage complet pour éviter qu'une session zombie continue de tourner en arrière-plan.
- **Couverture** : test14 (assert token null après logout, login fonctionne ensuite).

### INV-ANDROID-503 [C] ✅ Logout envoie DELETE /api/devices/fcm-token jusqu'au bout, même écran fermé (révisé 2026-10-22)
`performLogout()` appelle `deleteFcmToken(auth, FcmTokenDeleteRequest(deviceId))` (jeton et `deviceId` lus **avant** `clear()`) dans une coroutine **indépendante de l'écran** (`CoroutineScope(Dispatchers.IO)`) : la fermeture du dashboard (`finish()`) ne l'annule pas. La déconnexion n'attend pas la réponse ; un échec réseau ne l'empêche pas.
- **Pourquoi** : retirer l'appareil côté backend → plus de push, et l'utilisateur n'apparaît plus « En attente » (INV-143).
- **Révision 2026-10-22** : l'appel était lancé dans `lifecycleScope` puis `finish()` détruisait l'activité → coroutine annulée, requête rarement partie. Prod : timo, déconnecté de tous ses téléphones, restait « En attente » (2 inscriptions fantômes). Le backend nettoie aussi les fantômes d'une même installation (INV-153).
- **Couverture** : Espresso `LogoutDeviceTest`.

### INV-ANDROID-504 [H] ⚠️ Refresh token automatique toutes les 12h
`tokenRefreshIntervalMs = 12 * 60 * 60 * 1000L` (12h, hardcodé). Coroutine dédiée `startTokenRefresh()` : `while (isActive) { delay(interval); tryRefreshToken() }`.
- **Pourquoi** : garder la session valide sans forcer l'utilisateur à se relogger. 12h couvre largement une astreinte nuit.
- **Couverture** : test16 (avec override à 3s pour tester 2 cycles en 6s).

### INV-ANDROID-505 [C] ⚠️ Refresh 2xx → nouveau token en prefs + en mémoire service
Sur `refreshToken.isSuccessful`, `newToken = body.access_token` → `prefs.putString("token", newToken)` + `this.token = newToken`.
- **Pourquoi** : polling/heartbeat suivants utilisent immédiatement le nouveau token, pas de 401 intermédiaire.
- **Révision INV-079 (2026-06-15)** : `tryRefreshToken()` envoie maintenant le `refresh_token` (UUID opaque) dans le body de `POST /auth/refresh`, pas l'access expiré en header. Stocké dans `prefs.refresh_token` au login (cf INV-079). Le nouveau access reçu remplace l'ancien dans prefs+mémoire comme avant.

### INV-ANDROID-506 [C] ⚠️ Refresh échoué → sonnerie locale + message permanent, PAS logout silencieux (révisé 2026-06-15)
`forceLogout()` NE force PAS de retour à MainActivity. Au lieu : `authErrorMessage = "Votre session a expiré..."` puis `authErrorAlarm = true` puis `AppLogger.log("Auth", "ERREUR: $authErrorMessage")`. Bandeau permanent visible, sonnerie démarrée, bouton "Reconnexion" visible.
- **Pourquoi** : un logout silencieux = l'utilisateur manque des alarmes sans savoir pourquoi. Mieux vaut une alerte bruyante qui le force à agir.
- **Changement 2026-06-15 (INV-079)** : ce code path est désormais **très rare**. Le refresh token côté serveur (cf INV-079) est éternel sauf si révoqué — l'app peut rester éteinte des semaines et le refresh marchera au retour. `forceLogout()` ne se déclenche qu'en cas de révocation admin, suppression du user, ou backend indisponible > 1 cycle de refresh. Avant INV-079, la fenêtre était 24h (TTL JWT access).
- **Bug ordre log fixé (2026-06-15)** : avant, `AppLogger.log("Auth", "ERREUR: ${authErrorMessage}")` était appelé AVANT l'assignation de `authErrorMessage`, donc loguait toujours "ERREUR: null". L'ordre est maintenant : assignation → set flag → log avec le message correct.
- **Logs AppLogger ajoutés (INV-079)** : visibilité complète sur le path auth — `"Polling 401 → tentative refresh"`, `"Refresh OK"`, `"Refresh KO HTTP <code>"`, `"Refresh erreur reseau : <msg>"`, `"Refresh impossible : refresh_token absent"`. Le bouton "Envoyer les logs" expose maintenant exactement ce qui s'est passé sur l'auth.
- **Couverture** : test17.

### INV-ANDROID-507 [M] ⚠️ Token valide en prefs au démarrage → direct au dashboard (pas de re-login)
MainActivity : `savedToken != null → goToDashboard(savedToken)` + `return` (skip login UI).
- **Pourquoi** : UX. Relogin forcé uniquement si token absent (après logout explicite ou premier lancement).

### INV-ANDROID-508 [C] ✅ Appels des écrans : token courant des prefs ; 401 → un refresh, puis la requête est rejouée une fois (2026-11-09)
Tout appel authentifié lancé par un écran lit le token **courant** dans `prefs.token` au moment de l'appel, jamais une copie prise à l'ouverture de l'écran (extra `token` de l'intent). Cela couvre le dashboard (acquittement, historique, `/auth/me`, enregistrement FCM), l'acquittement d'`AlarmActivity`, les écrans du menu (INV-ANDROID-011) et l'enregistrement d'un nouveau token FCM par `AlarmFirebaseService.onNewToken` (amendé le 2026-11-10, demande du propriétaire : il partait avec `prefs.token` sans renouvellement sur 401 ; le serveur gardait l'ancien token FCM jusqu'à la prochaine ouverture du tableau de bord).
Sur HTTP 401, l'app renouvelle l'access token **une fois** via `POST /auth/refresh` avec `prefs.refresh_token` (le même code que le service, cf INV-ANDROID-505), stocke le nouveau token en prefs, puis rejoue la requête **une fois** avec lui.
- **Deux 401 simultanés → un seul `POST /auth/refresh`** : le renouvellement est sérialisé. Si le token des prefs a changé depuis l'appel en échec, il est réutilisé sans rappeler le serveur.
- **Refresh impossible** (pas de `refresh_token`, 401 de `/auth/refresh`, erreur réseau) → l'erreur d'origine s'affiche comme avant (ex. toast « Échec (HTTP 401) : Invalid token »). Pas de nouvelle tentative, pas de déconnexion, pas de nouvelle UI. La sonnerie et le bandeau d'INV-ANDROID-506 restent le travail du service de polling.
- **Logs du refresh impossible, sans inonder le journal** (amendé le 2026-11-10, demande du propriétaire) : une même cause d'échec (« Refresh impossible : refresh_token absent… », « Refresh KO HTTP <code>… », « Refresh erreur reseau : <message> ») est écrite dans `AppLogger` au plus une fois par 5 min. Une cause différente de la précédente est écrite tout de suite, et après un refresh réussi le premier échec suivant l'est aussi : la première occurrence et chaque changement restent le diagnostic. Chaque appel tente toujours son refresh ; seuls les logs changent. Pourquoi : l'historique du dashboard, toutes les 10 s, ajoutait une ligne à chaque échec et remplissait les 500 lignes du journal (INV-ANDROID-107) en ~80 min.
- **Pourquoi** : demande du propriétaire (2026-11-09, app 1.9.4) : « HTTP 401 Invalid token en changeant d'écran ». L'access JWT vit 24 h et le backend répond 401 « Invalid token » dès qu'il a expiré. Seul le service de polling le renouvelait (401 du poll, toutes les 12 h, INV-ANDROID-504). Or ce service ne tourne pas pour un utilisateur hors astreinte : son token n'était jamais renouvelé et chaque écran du menu affichait l'erreur. De plus, le dashboard gardait le token de son ouverture : ouvert depuis plus de 24 h, son bouton Acquitter envoyait un token expiré, même quand le service avait renouvelé celui des prefs.
- **Couverture** : Espresso `TokenRefreshTest` ; `::nouveau_token_fcm_avec_token_expire_renouvelle_puis_enregistre`, `::refresh_impossible_une_ligne_de_log_par_cause` (RED 2/2 puis verts sur émulateur, AVD alarm_repro, 2026-11-10 ; classe 7/7).

---

## 7. FCM et push

### INV-ANDROID-600 [C] ⚠️ Push FCM avec alarm_id → démarre le foreground service en mode veille
`AlarmFirebaseService.onMessageReceived` → si `data["alarm_id"] != null`, delegue à `AlarmWakeUpHandler.onAlarmPushReceived(context, alarmId, title, severity)` → `startForegroundService(AlarmPollingService, started_by_fcm=true)` si pas déjà running.
- **Pourquoi** : les users NON-astreinte ne maintiennent pas le foreground service actif (économie batterie). FCM haute priorité les réveille quand une alarme tombe sur leur position dans la chaîne.
- **Sonnerie portée par le service** (2026-10-16) : `AlarmPollingService` lance lui-même `AlarmSoundManager` dès qu'il voit une alarme non acquittée, et le coupe quand elle est acquittée ou terminée. Avant, seuls `AlarmActivity` et `DashboardActivity` sonnaient → téléphone en veille, app fermée, on voyait seulement une notif, et la sonnerie partait à l'ouverture de l'app (bug terrain). Un seul lecteur est partagé par toute l'app (pas de double son, un ack depuis un écran coupe tout). Android 14+ : l'autorisation « plein écran » est demandée une fois (`fsi_permission_asked`) pour que `AlarmActivity` s'affiche sur l'écran verrouillé ; si elle manque ensuite, bandeau permanent sur le tableau de bord (INV-ANDROID-709).
- **Push data-only obligatoire** (2026-10-15) : le backend n'envoie **aucun** bloc `notification` FCM, seulement `data` (`title`/`body` inclus) + `android.priority=high`. Avec un bloc `notification`, app en arrière-plan, Android affiche lui-même la notif (2 vibrations) et `onMessageReceived` n'est **jamais** appelé → pas de service, sonnerie seulement à l'ouverture de l'app (bug terrain constaté).
- **Manque** : aucun test n'injecte un push FCM et vérifie le démarrage du service. Testable via `AlarmWakeUpHandler` en isolation (pas Firebase).

### INV-ANDROID-601 [H] ⚠️ FCM type=escalation_update met à jour les prefs **et** réconcilie le heartbeat
`if (msgType == "escalation_update")` → délègue à
`AlarmWakeUpHandler.onEscalationPushReceived(context, position, isOncall)`, qui :
1. écrit `escalation_position` et `is_oncall` en prefs ;
2. **si `isOncall`** et qu'un token est stocké et que le service ne tourne pas déjà
   (même garde qu'INV-ANDROID-602) → `startForegroundService(AlarmPollingService)` ;
3. **sinon** → `stopService(AlarmPollingService)`, **sauf si `started_by_fcm`** est
   vrai : un service démarré par un push d'alarme doit survivre jusqu'à
   l'acquittement, sinon on fait taire une alarme en cours.

- **Pourquoi** : quand un admin modifie la chaîne, le backend pousse à chaque user
  **présent dans la nouvelle chaîne** sa position, pour qu'il la voie **sans relancer
  l'app**. Le point 2 est la correction du 2026-10-12 : avant, le push écrivait les
  prefs et s'arrêtait là (« early return, pas de démarrage service »). Or
  `DashboardActivity` ne démarre le heartbeat que dans son `onCreate` — un user promu
  en position 1 restait donc **sans heartbeat jusqu'à une relance de l'app**, et le
  serveur le croyait hors ligne. C'est le point 2 qui rend vraie la promesse « sans
  relancer l'app » pour la partie fonctionnelle, pas seulement pour l'affichage.
- **Notif visible** (2026-10-15) : le push étant data-only (cf INV-ANDROID-600), `AlarmFirebaseService` affiche lui-même une notif (canal `escalation_channel`) avec `title`/`body`. Obligatoire aussi côté FCM : un push haute priorité sans notif visible fait dégrader les suivants en priorité normale (retardés par Doze).
- **Affichage** : `updateGuardBadge()` **et** `updateDrawerGuardStatus()` sont appelés
  dans le tick 1 Hz d'`updateStatus()`. Le second y a été ajouté le 2026-10-12 : il
  n'était appelé que dans `onCreate`, donc le texte du tiroir restait faux après un
  push (le badge, lui, était bien rafraîchi).
- **Trou connu** : un user **retiré** de la chaîne ne reçoit **aucun** push (le backend
  n'itère que sur `user_ids`, cf `backend/app/api/config.py:204`). Son app garde donc
  `is_oncall` à sa valeur précédente et continue d'envoyer un heartbeat comme si elle
  était de garde, jusqu'au prochain login. À traiter côté backend (pousser aussi aux
  users retirés), pas côté app.
- **Couverture** : `AlarmEscalationPushTest` (androidTest, 3 cas) — transitions de prefs
  sur promotion, rétrogradation, et promotion sans token stocké. **Écrit mais jamais
  exécuté** : le source set `androidTest` ne compile pas sur `master` (cassure antérieure,
  11 erreurs — ID de vues disparus dans `AlarmE2ETest.kt`, dérive de signature
  `getAlarmHistory` dans `FakeApiService.kt`). Vérifié : le fichier compile seul, une fois
  les deux fichiers cassés mis de côté. Non couvert par un test : le démarrage/arrêt
  effectif du foreground service (demande un device + permission de notification) et la
  garde `started_by_fcm` — le handler ne touche pas cette préf, donc elle n'est pas
  observable par ce biais.

### INV-ANDROID-602 [H] ⚠️ FCM push reçu alors que service déjà running → ignoré
`if (!AlarmPollingService.isRunning) { start }` → sinon juste un log. Le polling en cours captera l'alarme au prochain tick (3s max).
- **Pourquoi** : éviter de redémarrer un service déjà sain. Évite aussi les race conditions (double-start).

### INV-ANDROID-603 [H] ❌ FCM onNewToken → re-registration automatique côté backend
`AlarmFirebaseService.onNewToken(newToken)` → `registerFcmToken(authToken, FcmTokenRequest(token, deviceId))` via `scope.launch`. Silencieux : pas de notification à l'utilisateur.
- **Pourquoi** : FCM peut régénérer le token sans prévenir l'app (réinstall, reset cloud messaging). Si le backend garde l'ancien, les push n'arrivent plus.
- **Couverture** : aucune (difficile à tester sans Firebase live).

### INV-ANDROID-604 [M] ❌ Service démarré par FCM + alarme résolue + non-astreinte → stopSelf
Dans la boucle polling, si `alarms.isEmpty() && startedByFcm && !isOncall` → `prefs.putBoolean("started_by_fcm", false)` + `stopSelf()`. Le service ne consomme pas de batterie en continu pour les users en mode veille.
- **Pourquoi** : équilibre batterie / résilience. L'incident est fini, le user retourne en "dormance", FCM le réveillera au prochain.
- **Manque** : aucun test Espresso (testable via `AlarmPollingService` avec mock polling).

### INV-ANDROID-606 [C] ✅ Statut d'astreinte relu depuis la chaîne à chaque retour dans l'app — 2026-10-14
`DashboardActivity.onResume()` lit `GET /api/config/escalation` (public). La position de l'utilisateur (`user_id` en prefs) est appliquée par `AlarmWakeUpHandler.onEscalationPushReceived(position, position == 1)` : prefs mises à jour, heartbeat démarré ou arrêté.
- **Pourquoi** : le push `escalation_update` (INV-ANDROID-601) peut se perdre, par exemple à cause d'un token FCM périmé (l'admin avait 9 tokens enregistrés le 2026-10-14). L'app restait alors en veille, sans heartbeat, jusqu'à une reconnexion.
- **Couverture** : Espresso `AlarmResilienceTest::ouverture_app_reprend_l_astreinte_depuis_la_chaine`, `::ouverture_app_retrograde_si_plus_en_position_1`.

### INV-ANDROID-605 [L] ⚠️ Token FCM enregistré au login (DashboardActivity) et re-confirmé au onCreate
Double registration : `MainActivity.login()` et `DashboardActivity.onCreate()` appellent `registerFcmToken`. Idempotent côté backend (upsert par `device_id`).
- **Pourquoi** : robustesse. Si la première registration a foiré (réseau), le dashboard réessaye.

---

## 8. Plateforme Android

### INV-ANDROID-700 [C] ⚠️ Rotation bloquée en portrait sur MainActivity et DashboardActivity
Manifest : `android:screenOrientation="portrait"` + `android:configChanges="orientation|screenSize"` → l'activité n'est ni recréée ni tournée par le système.
- **Pourquoi** : layout optimisé portrait. Landscape casse la hero card et le timeline historique.
- **Caveat** : AlarmActivity N'a PAS cette restriction (pas de `screenOrientation` dans son manifest). Comportement voulu ? Voir questions ouvertes.
- **Couverture** : test13 force rotation landscape, vérifie `requestedOrientation == SCREEN_ORIENTATION_PORTRAIT` et que l'état UI est préservé (titre d'alarme visible après tentative rotation).
- **Grands écrans (2026-11-10, targetSdk 36, INV-ANDROID-708)** : Android 16 ignore le verrouillage d'orientation d'une app ciblant 36 sur un écran de largeur minimale ≥ 600 dp (tablette, pliable déplié). Sur téléphone, rien ne change. L'app garde le portrait partout par la dérogation `android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY` (manifest, `<application>`), valable jusqu'à targetSdk 36 ; elle ne joue plus à partir de targetSdk 37. Vérifié sur l'AVD alarm_api36 en tablette simulée (`wm size 2560x1600`, paysage) : `requestedOrientation=PORTRAIT`, `letterboxReason=FIXED_ORIENTATION`. À traiter avant de passer à targetSdk 37 : mise en page paysage, ou écrans centrés. Non testé sur tablette ou pliable réels.

### INV-ANDROID-701 [C] ⚠️ Foreground service requis pour le polling (Android 8+ compatible)
`AlarmPollingService` démarre via `startForegroundService()` + `startForeground(NOTIFICATION_ID, notification)` avec `IMPORTANCE_LOW` (notification discrète). `foregroundServiceType="specialUse"` dans manifest.
- **Pourquoi** : Android 8+ tue les background services en quelques minutes. Seul un foreground service survit en fond avec une notification persistante.

### INV-ANDROID-702 [H] ⚠️ Full-screen intent pour afficher AlarmActivity depuis le service
Notification construite avec `setFullScreenIntent(pi, true)` + `PRIORITY_MAX` + `CATEGORY_ALARM` + channel `IMPORTANCE_HIGH` + `setBypassDnd(true)` + `lockscreenVisibility=PUBLIC`.
- **Pourquoi** : mécanisme officiel Android 10+ pour forcer l'apparition d'une activité urgente par-dessus tout (y compris lockscreen). Nécessite permission `USE_FULL_SCREEN_INTENT`.
- **Couverture** : `LockScreenAlarmTest`, et essai sans instrumentation sur l'AVD alarm_api36 (Android 16, cible 36), cf INV-ANDROID-708. Sur l'AVD, après une installation neuve (`adb install`), l'appop `USE_FULL_SCREEN_INTENT` reste au défaut et l'écran plein écran fonctionne. Non testé : téléphone réel, Doze.
- **Autorisation retirée** (Android 14+) : l'écran plein écran n'apparaît plus, même téléphone verrouillé ; l'alarme n'est qu'une notification (`FSI_REQUESTED_BUT_DENIED`), la sonnerie part du service. Constaté sur l'AVD alarm_api36 le 2026-11-12 (`appops set … USE_FULL_SCREEN_INTENT deny`, écran éteint et verrouillé par code). Bandeau permanent sur le tableau de bord : INV-ANDROID-709.
- **Téléphone déverrouillé et en cours d'utilisation (constaté le 2026-11-12)** : Android n'ouvre pas l'écran d'alarme, même avec l'autorisation. Il affiche la notification en bandeau flottant (heads-up) en haut de l'écran ; la sonnerie part du service ; un appui sur la notification ouvre l'écran d'alarme. Tableau de bord ouvert : même chose, la carte d'alarme du tableau de bord montre l'alarme. C'est la règle d'Android pour les notifications plein écran. Depuis la 1.0.0, l'app n'ouvre l'écran d'alarme que par cette notification, jamais elle-même. Vérifié sur l'AVD alarm_api36, APK release sans instrumentation, faux backend HTTP, alarme reçue par le vrai service : 1.9.8 (cible 34) et 1.9.10 (cible 36), installation neuve et mise à jour en place depuis la 1.9.8 ; comportement identique dans les trois cas (verrouillé : écran d'alarme en 4 à 5 s ; autre app devant ou tableau de bord ouvert : bandeau flottant, écran d'alarme à l'appui). Le passage à la cible 36 (INV-ANDROID-708) n'a rien changé ici. Ce que l'app doit faire dans ce cas n'est pas tranché : question 10.

### INV-ANDROID-703 [C] ⚠️ Permission POST_NOTIFICATIONS demandée à l'utilisateur sur Android 13+
DashboardActivity `onCreate` : si `SDK >= TIRAMISU` et non grantée, `requestPermissions([POST_NOTIFICATIONS], 100)`.
- **Pourquoi** : sans cette permission, aucune notification ne sort → full-screen intent ignoré → AlarmActivity non lancée par le service → alarme manquée.
- **Limite** : si l'utilisateur refuse, l'app continue mais les push sont muets. Voir questions ouvertes.

### INV-ANDROID-704 [C] ✅ Reprise du heartbeat après redémarrage du téléphone ou relance par Android — corrigé 2026-10-14
- **Démarrage / mise à jour** : `BootReceiver` (`BOOT_COMPLETED`, `MY_PACKAGE_REPLACED`, permission `RECEIVE_BOOT_COMPLETED`) relance `AlarmPollingService` si l'utilisateur est d'astreinte (même chemin que `AlarmWakeUpHandler.onEscalationPushReceived`).
- **Relance par Android (`START_STICKY`)** : l'intent arrive sans extra. Le service lit alors le token sauvegardé dans les prefs. Avant, il s'arrêtait (`token == null`), et **l'app plantait** (`RemoteServiceException` : `startForeground()` jamais appelé).
- **Arrêt sans plantage** : `startForeground()` est appelé dès `onCreate()`. La rétrogradation envoie `ACTION_STOP` au lieu de `stopService()`, car un `stopService()` juste après `startForegroundService()` faisait planter l'app.
- **Pourquoi** : bug terrain 2026-10-14. Il fallait se déconnecter puis se reconnecter pour réapparaître en ligne.
- **Couverture** : Espresso `AlarmResilienceTest` (`demarrage_du_telephone_*`, `relance_par_android_sans_intent_*`). Le RED a été prouvé : échec, puis plantage de l'app avec le code d'origine.

### INV-ANDROID-705 [H] ✅ Mise à jour intégrée : l'app s'installe elle-même quand une release plus récente existe (2026-11-05)
Décision du propriétaire du 2026-11-05.
- **Release uniquement** : un APK `debug` ne se met jamais à jour.
- **Détection** (amendé le 2026-11-06) : **chaque fois que le tableau de bord revient au premier plan** (ouverture de l'app, retour depuis l'arrière-plan ou depuis un autre écran), puis **toutes les 15 min** tant qu'il reste ouvert (même en arrière-plan), l'app compare sa version (`BuildConfig.VERSION_NAME`, INV-ANDROID-109) à `version` de `GET /health` (INV-164) du nœud qui répond. Comparaison **numérique** `X.Y.Z` (`1.10.0` > `1.9.0`). Une version qui n'est pas exactement `X.Y.Z`, d'un côté ou de l'autre (`1.8.0-3-gabc1234`, sha court `abc1234`, `dev`), est ignorée : rien n'est proposé. `/health` en erreur (dont 503) ou injoignable : rien, nouvel essai à la vérification suivante. Jamais deux vérifications en même temps (un même APK n'est jamais téléchargé deux fois à la fois).
  - **Pourquoi l'amendement (2026-11-06)** : avec « à l'ouverture puis toutes les 6 h », un téléphone dont l'app tournait déjà quand les serveurs sont passés en 1.9.1 n'a rien proposé : rouvrir l'app depuis les applis récentes ne relançait pas la vérification, il a fallu forcer son arrêt. Et le 404 normal entre le déploiement des serveurs et la publication de la release repoussait l'essai suivant de 6 h.
- **Téléchargement** : serveur plus récent → l'app télécharge, dans son cache privé, depuis la release GitHub publique `https://github.com/claude-murgat/Alarm2.0/releases/download/vX.Y.Z/`, l'empreinte `alarme-murgat-vX.Y.Z-X.Y.Z.apk.sha256` (contenu « `<sha256 hex>  <nom>` », publiée par `android-release.yml`) puis l'APK `alarme-murgat-vX.Y.Z-X.Y.Z.apk`. L'empreinte SHA-256 est vérifiée **avant tout le reste** : différente (ou illisible) → APK supprimé, événement dans les logs, rien n'est proposé, nouvel essai à la vérification suivante. Un APK déjà téléchargé et vérifié n'est pas retéléchargé. Le serveur annonce la version dès son déploiement, avant la publication de la release : un 404 est normal, nouvel essai plus tard. À jour : les APK téléchargés sont effacés.
- **Bandeau** : APK vérifié → bandeau « Mise à jour disponible : X.Y.Z » avec un bouton « Mettre à jour » sur le tableau de bord. Pendant le téléchargement : progression, cf INV-ANDROID-706.
- **Jamais pendant une alarme** (téléphone d'astreinte) : bouton pressé alors qu'une alarme est en cours (acquittée ou non) ou qu'une sonnerie retentit → rien n'est installé, le bandeau affiche « Mise à jour X.Y.Z reportée : alarme en cours », et l'installation part d'elle-même dès qu'il n'y a plus ni alarme ni sonnerie.
- **Autorisation « applis inconnues »** (une seule fois) : tant qu'Android n'autorise pas l'app à installer des applications, le bouton ouvre une boîte « Autorisation nécessaire » qui explique quoi faire et mène, par « Ouvrir les réglages », au réglage « Installer des applis inconnues » de l'app.
- **Installation** : `PackageInstaller` (session). Android affiche sa confirmation, sauf à partir d'Android 12, où la mise à jour peut se faire sans confirmation (`USER_ACTION_NOT_REQUIRED`, l'app se met à jour elle-même). **Observé le 2026-11-06** (téléphone du propriétaire, Android 15) : 1.9.0 → 1.9.1 fonctionne (bandeau, autorisation, installation), avec confirmation. **Corrigé le 2026-11-10** (INV-ANDROID-708) : cette confirmation venait d'une déclaration manquante. Sans `UPDATE_PACKAGES_WITHOUT_USER_ACTION` dans le manifest, Android demande toujours confirmation, même à une app qui se met à jour elle-même ; et l'app n'étant pas au premier plan (fin d'alarme, écran d'accueil), Android bloque l'ouverture de cette confirmation (« Background activity launch blocked ») : rien ne s'affiche et rien ne s'installe. Vérifié sur l'AVD alarm_api36, mise à jour réelle sans instrumentation : sans la déclaration, « confirmation demandée », bloquée en arrière-plan ; avec, installation sans fenêtre, au premier plan comme en arrière-plan. L'APK qui déclenche l'installation doit porter la déclaration : la mise à jour depuis une version plus ancienne demande encore confirmation une dernière fois. La fenêtre Play Protect (INV-ANDROID-707) est une autre fenêtre. Si Android redemande malgré tout confirmation alors que l'app n'est pas au premier plan, rien ne s'ouvre ; l'APK reste proposé. Après l'installation, `BootReceiver` (`MY_PACKAGE_REPLACED`, INV-ANDROID-704) relance la surveillance.
- **Logs** : chaque étape est tracée dans `AppLogger` (export INV-ANDROID-107/108) : version disponible, téléchargement, empreinte vérifiée ou invalide, report pour alarme, autorisation manquante, installation lancée, statut renvoyé par Android, app mise à jour.
- **Première fois** : la première version qui contient cette fonction s'installe à la main, une fois, comme avant. Les suivantes arrivent par l'app.
- **Pourquoi** : les mises à jour se faisaient à la main sur chaque téléphone, depuis la page des releases. Un téléphone d'astreinte resté sur une vieille version passe à côté des correctifs.
- **Couverture** : Espresso `SelfUpdateTest` (téléchargement et installeur remplacés par un faux via `UpdateProvider.override`) : bandeau, adresse de téléchargement et installation de l'APK vérifié ; serveur mis à jour pendant que l'app est ouverte → bandeau au retour au premier plan, intervalle de 15 min ; même version, plus ancienne, comparaison numérique ; version qui n'est pas `X.Y.Z` ; build `debug` ; empreinte différente (dans ces cas, comme à l'ouverture avant le déploiement des serveurs, « rien n'est proposé » : pas de téléchargement de l'APK, **pas de bandeau de mise à jour** — `R.id.updateBanner` non affiché —, pas d'installation ; amendé le 2026-11-10, demande du propriétaire : on vérifiait l'absence de tout texte « Mise à jour » sur le tableau de bord, or l'entrée du menu fermé s'appelle désormais « Mise à jour », INV-ANDROID-706) ; alarme en cours (non acquittée puis acquittée) puis installation à la fin de l'alarme ; autorisation absente.
- **Non testé** : l'installation d'un APK release signé avec la clé de prod (essais de 2026-11-10 faits avec le même APK debug réinstallé sur lui-même) ; téléphone réel ; Play Protect (absent de l'AVD).

### INV-ANDROID-706 [H] ✅ Écran « Mise à jour » et progression du téléchargement (2026-11-09, amendé le 2026-11-10 et le 2026-11-12)
Demande du propriétaire du 2026-11-09. La mise à jour intégrée (INV-ANDROID-705) se voit et se relance depuis un écran du menu. Le serveur reste la seule source de disponibilité (`version` de `GET /health`).
- **Entrée du menu** « Mise à jour », pour tous (INV-ANDROID-011) : écran du même modèle que les autres (titre « Mise à jour », retour, portrait). Au singulier depuis le 2026-11-10 (demande du propriétaire ; « Mises à jour » avant), entrée du menu et titre de l'écran.
- **L'écran affiche** :
  - **Version installée** : `BuildConfig.VERSION_NAME` ;
  - **Dernière version annoncée par le serveur** : `version` de `GET /health` à la dernière vérification, « inconnue » si le serveur n'a pas répondu (erreur dont 503, injoignable, pas de `version`) ;
  - **État**, en une phrase :
    - « À jour » : rien à proposer (même version, plus ancienne, ou version qui n'est pas `X.Y.Z`) ;
    - « Version X.Y.Z disponible — téléchargement… N % » avec une barre de progression, N = octets reçus / `Content-Length` de l'APK (espace insécable avant « % » ; sans `Content-Length` : barre indéterminée, sans pourcentage) ;
    - « Version X.Y.Z prête à installer » : APK vérifié ;
    - « Mise à jour reportée : alarme en cours » ;
    - « Téléchargement impossible, nouvel essai à la prochaine vérification » : 404, réseau, empreinte différente ;
    - « Serveur injoignable, nouvel essai à la prochaine vérification » ;
    - « Version de développement : pas de mise à jour » : build `debug` ;
    - « Vérification en cours… » : pas encore de résultat ;
  - **Dernière vérification** : « Dernière vérification : jj/mm hh:mm » (heure du téléphone), « jamais » avant la première.
- **« Vérifier maintenant »** : lance tout de suite la même vérification que le tableau de bord (même code, même règle : jamais deux vérifications en même temps), grisé pendant qu'une vérification tourne. L'écran suit le résultat sans qu'on le quitte. Ouvrir l'écran lance aussi une vérification.
- **« Installer »** : visible seulement quand l'APK est prêt. Mêmes règles que « Mettre à jour » du bandeau : jamais pendant une alarme (→ « reportée », puis installation d'elle-même à la fin de l'alarme), boîte « Autorisation nécessaire » d'abord si Android n'autorise pas l'app à installer des applications. **Bouton bleu, du même style que « Mettre à jour » du bandeau** (un seul style `UpdateButton` : fond `#00A2E5`, texte blanc gras ; amendé le 2026-11-10, demande du propriétaire). « Vérifier maintenant » garde son style.
- **« Réglage Play Protect »** : affiche la boîte qui explique le réglage Play Protect, cf INV-ANDROID-707 (2026-11-10, amendé le 2026-11-10 et le 2026-11-12). Seul chemin vers cette boîte : l'app ne l'ouvre plus d'elle-même. Ni la boîte ni le bouton ne promettent des mises à jour sans fenêtre Play Protect ; description TalkBack du bouton : « Comment activer le réglage Play Protect, qui peut réduire la fenêtre Play Protect des mises à jour ».
- **Bandeau du tableau de bord** : pendant le téléchargement de l'APK, « Mise à jour X.Y.Z : téléchargement… N % » avec la même barre, sans bouton ; puis « Mise à jour disponible : X.Y.Z » et « Mettre à jour » (INV-ANDROID-705). Caché dans les autres états (à jour, échec, injoignable, debug).
- **Un seul état** partagé par le bandeau et l'écran : ils affichent toujours la même chose. Un APK prêt le reste si la vérification suivante n'aboutit pas (serveur injoignable, empreinte injoignable) ; un report pour alarme survit aux vérifications suivantes.
- **Accessibilité** : boutons décrits pour TalkBack, barres de progression étiquetées.
- **Pourquoi** : le propriétaire ne voyait rien entre l'annonce d'une version par le serveur et l'apparition du bandeau (téléchargement de l'APK sans retour visible), ni pourquoi rien n'était proposé ; il fallait attendre la vérification suivante (15 min ou retour au premier plan).
- **Couverture** : Espresso `UpdateScreenTest` (faux du même modèle que celui de `SelfUpdateTest`, APK retenu à 42 % pour observer la progression) : `menu_ouvre_l_ecran_versions_installee_et_annoncee_a_jour`, `progression_du_telechargement_sur_le_bandeau_et_l_ecran_puis_prete`, `verifier_maintenant_relance_la_verification_sans_quitter_l_ecran`, `installer_depuis_l_ecran_installe_l_apk_verifie`, `alarme_en_cours_installation_reportee_puis_lancee_a_la_fin_de_l_alarme`, `telechargement_impossible_etat_d_echec`, `serveur_injoignable_version_annoncee_inconnue_un_apk_pret_le_reste`, `build_debug_message_de_developpement`. RED 0/8 puis verts 8/8 sur émulateur (AVD alarm_repro, 2026-11-09), `SelfUpdateTest` 8/8 ; suite complète 99/99. Amendement du 2026-11-10 : `menu_ouvre_l_ecran_versions_installee_et_annoncee_a_jour` vérifie l'entrée « Mise à jour » et le titre de l'écran, `bouton_installer_du_meme_style_que_mettre_a_jour_du_bandeau` (fond, couleur et graisse du texte comparés à ceux du bouton du bandeau). RED puis verts sur émulateur (AVD alarm_repro, 2026-11-10) : `UpdateScreenTest` 9/9, `SelfUpdateTest` 8/8 ; suite complète 103/103.
- **Non testé** : la vraie progression d'OkHttp (`Content-Length` de GitHub) et la boîte « Autorisation nécessaire » ouverte depuis l'écran (même code que le bandeau, testé par `SelfUpdateTest`).

### INV-ANDROID-707 [H] ✅ Réglage Play Protect expliqué sur demande, sans promettre la fin de la fenêtre Play Protect (2026-11-10, amendé le 2026-11-10 et le 2026-11-12)
Demande du propriétaire du 2026-11-10. Amendé le 2026-11-10 après un essai sur un vrai téléphone : une boîte de l'app explique le réglage, au lieu d'ouvrir l'écran interne de Google Play services (voir « Pourquoi l'amendement du 2026-11-10 »). Amendé le 2026-11-12 après un autre essai sur un vrai téléphone (option A du propriétaire) : la boîte ne s'ouvre plus d'elle-même et ne promet plus que la fenêtre disparaît (voir « Pourquoi l'amendement du 2026-11-12 »).
- **Le problème** : à chaque nouvel APK installé par la mise à jour intégrée (INV-ANDROID-705/706), Google Play Protect peut afficher sa fenêtre d'analyse (« Envoyer l'appli pour une vérification de sécurité » / « Installer sans analyser »). Une app ne peut pas la supprimer (https://developers.google.com/android/play-protect/warning-dev-guidance). Le réglage Play Protect « Améliorer la détection des applis malveillantes » peut la réduire, **sans garantie** : sur le téléphone du propriétaire, elle revient avec le réglage activé.
- **Seul moyen sûr** d'éviter la fenêtre : distribuer l'app par Google Play. Non fait : l'app arrive par les releases GitHub (INV-ANDROID-705).
- **Jamais d'elle-même** : l'app n'affiche jamais seule la boîte « Réglage Play Protect », quel que soit le build : ni à l'ouverture du tableau de bord, ni au retour au premier plan, ni à la fin d'une alarme. Seul le bouton de l'écran « Mise à jour » l'affiche.
- **Demandes « une fois » du tableau de bord** : la boîte n'en fait plus partie. Au plus une demande par retour au premier plan, ordre inchangé : exemption d'optimisation de la batterie (INV-ANDROID-309), puis écran d'alarme plein écran (Android 14+). Celle qui s'affiche est la seule de ce retour ; la suivante attend le retour suivant.
- **Préférence retirée** : `install_prefs` (`play_protect_asked`), qui retenait l'ouverture automatique, n'est plus lue ni écrite. Pas de migration : une valeur laissée par 1.9.10 reste sans effet.
- **Bouton « Réglage Play Protect »** sur l'écran « Mise à jour » (INV-ANDROID-706) : affiche la boîte à tout moment, quel que soit le build.
- **La boîte « Réglage Play Protect »** (boîte de l'app, `AlertDialog`) : la ligne « Ce réglage peut réduire la fenêtre d'analyse Play Protect lors des mises à jour, sans garantie : sur certains téléphones, Android la montre quand même. Il suffit alors d'appuyer sur « Installer » ou « Analyser ». », puis les étapes, exactement :
  1. « Ouvrir le Play Store » ;
  2. touchez votre photo de profil (en haut à droite) ;
  3. « Play Protect » ;
  4. la roue ⚙ en haut à droite ;
  5. activez « Améliorer la détection des applis malveillantes ».

  Boutons « Ouvrir le Play Store » et « Plus tard » (ferme la boîte, rien ne s'ouvre). La boîte n'ouvre rien tant qu'on n'a pas répondu. Elle ne dit jamais que la fenêtre disparaît : l'ancienne ligne « Une fois ce réglage activé, les mises à jour s'installent sans la fenêtre Play Protect. » est retirée. Chemin publié par Google : https://support.google.com/android/answer/2812853.
- **« Ouvrir le Play Store »** : lance l'app Play Store (`packageManager.getLaunchIntentForPackage("com.android.vending")`), avec le toast « Activez « Améliorer la détection des applis malveillantes » ». Le manifest déclare `com.android.vending` dans `<queries>` : sans cette déclaration, Android 11 et plus peut cacher le Play Store à l'app (`getLaunchIntentForPackage` renvoie alors null). Play Store absent, désactivé ou sans écran d'accueil → repli sur les réglages « Sécurité » d'Android (`Settings.ACTION_SECURITY_SETTINGS`, qui mènent à Google Play Protect), même toast. Rien ne s'ouvre → toast « Ouvrez le Play Store à la main », jamais de plantage.
- **Toasts courts** : depuis Android 12, Android coupe un toast après deux lignes (constaté sur l'émulateur Android 16 : la fin de l'ancien toast devenait « les mises à jour… »). La raison du réglage est dans la boîte ; le toast ne rappelle que son nom.
- **Jamais l'écran interne de Google Play services** : `com.google.android.gms/.security.settings.VerifyAppsSettingsActivity` n'est plus lancé, ni aucun autre écran de Google Play services. Aucun intent documenté n'ouvre la page Play Protect du Play Store ni son réglage : la boîte donne le chemin.
- **Logs** : chaque étape dans `AppLogger` (export INV-ANDROID-107/108) : boîte affichée, « Plus tard », Play Store ouvert, Play Store absent et repli sur les réglages « Sécurité », rien d'ouvrable (« aucun réglage Play Protect »).
- **Limite** : l'app ne peut savoir ni si le réglage est activé, ni si Android montrera la fenêtre : aucune API publique ne l'expose.
- **Pourquoi** : sans ce réglage, chaque mise à jour intégrée peut s'arrêter sur la fenêtre Play Protect, à laquelle il faut répondre à la main sur chaque téléphone.
- **Pourquoi l'amendement du 2026-11-10** : constaté sur le téléphone du propriétaire (1.9.9, build release, Android 15, Crosscall). « Réglage Play Protect » de l'écran « Mise à jour » ouvrait l'écran Play Protect de Google Play services, qui charge sans fin ; l'ouverture automatique visait le même écran. Cet écran (`VerifyAppsSettingsActivity`) est une activité interne de Google Play services, non documentée. Il s'affichait sur les émulateurs (Google Play services 20.18 et 25.26). Sur le téléphone, il démarre sans erreur, donc le repli ne jouait pas, puis il tourne sans fin, et l'app ne peut pas le voir. Google ne documente que le chemin à la main, dans le Play Store (https://support.google.com/android/answer/2812853) ; aucun intent officiel n'ouvre cette page.
- **Pourquoi l'amendement du 2026-11-12** : constaté par le propriétaire sur son téléphone (Crosscall, Android 15, app 1.9.10). Réglage « Améliorer la détection des applis malveillantes » activé, la mise à jour intégrée demande encore d'analyser l'app : sur ce téléphone, le réglage ne supprime pas la fenêtre Play Protect. La boîte promettait le contraire (« Une fois ce réglage activé, les mises à jour s'installent sans la fenêtre Play Protect ») et s'ouvrait d'elle-même une fois par installation (`install_prefs`) : une promesse fausse, affichée sans qu'on la demande. Option A du propriétaire : plus d'ouverture automatique, le bouton reste, la boîte dit que la fenêtre peut revenir et comment y répondre.
- **Couverture** : Espresso `PlayProtectTest` (Play Store, réglages « Sécurité » et écran interne de Google Play services stubbés par Espresso-Intents ; Play Store installé ou absent simulé par `PlayProtect.launcher`, car les AVD n'ont qu'un Play Store factice sans écran d'accueil ; build release simulé par `UpdateProvider.override` ; toast vérifié par son événement d'accessibilité ; boîte vérifiée par Espresso, titre, texte exact, « sans garantie » présent, ancienne promesse absente, boutons). Jamais d'elle-même : `premiere_ouverture_du_tableau_de_bord_aucune_boite` (release : ouverture, retour au premier plan, relance), `fin_d_alarme_aucune_boite` (alarme en cours, acquittée, terminée, puis retour au premier plan), `une_seule_demande_par_retour_au_premier_plan_batterie_puis_plus_rien` (vraie boîte « batterie » d'Android, fermée par retour : rien ensuite), `build_debug_rien`. Par le bouton de l'écran « Mise à jour » : `bouton_reglage_play_protect_affiche_la_boite_sans_promesse`, `ouvrir_le_play_store_lance_le_play_store_avec_le_toast`, `plus_tard_ferme_la_boite_rien_ne_s_ouvre`, `play_store_absent_repli_sur_les_reglages_securite_puis_rien_sans_plantage`. Chaque test vérifie qu'aucun intent ne vise l'écran interne de Google Play services ni Google Play services. Sur Android 16, l'événement du toast porte deux textes, le toast puis le nom de l'app : le test cherche le texte exact du toast parmi eux. La boîte est vérifiée avant les `intended()` qui suivent son apparition (sinon Espresso peut choisir l'écran encore sans focus et l'attendre en vain, `RootViewWithoutFocusException`). Amendement du 2026-11-10 : RED 7/8, puis verts 8/8 sur les AVD alarm_repro (Android 11) et alarm_api36 (Android 16) ; captures de la boîte sur les deux AVD. Amendement du 2026-11-12 : RED 7/8 sur le code d'avant, AVD alarm_repro (Android 11) : boîte affichée d'elle-même (« expected:<0> but was:<1> ») à la première ouverture, à la fin d'une alarme et après la boîte « batterie » ; ancien texte dans la boîte ouverte par le bouton (« Une fois ce réglage activé… ») ; `build_debug_rien` passait déjà. Puis verts 8/8. Suite complète 119/120, deux fois : seul `AlarmE2ETest.test25_logoutClearsAppLogger…` échoue (« Un Intent ACTION_CHOOSER doit avoir été émis »), il échoue aussi sur le code d'avant dans les mêmes conditions (suite complète), passe seul (2/2) et dans sa classe (35/35) : instable, sans lien avec ce changement. Capture de la boîte sur l'AVD alarm_repro (320 × 640) : texte entier, deux boutons visibles.
- **Non testé** : le réglage lui-même, son effet sur la fenêtre et le chemin dans le Play Store (écrans de Google, repris de l'aide de Google) ; le lancement du vrai Play Store et la déclaration `<queries>` (aucun AVD n'a de Play Store lançable) ; ce correctif sur un vrai téléphone.

### INV-ANDROID-708 [H] ✅ Cible Android 16 (targetSdk 36), écrans hors des barres système (2026-11-10)
Demande du propriétaire du 2026-11-10.
- **Cible** : `compileSdk = 36` et `targetSdk = 36` (Android 16) ; `minSdk = 26` inchangé. AGP 8.9.3, Gradle 8.11.1 et build-tools 35.0.0 (`android-release.yml`, `tier4-failback.yml`, `infra/runner-android`).
- **Pourquoi** : Play Protect affiche « Android App Compatibility Too Low » quand le targetSdk a plus de deux versions de retard sur Android. Android 17 (API 37) est sorti : 34 déclenche l'avertissement, 36 l'évite jusqu'à Android 18 inclus.
- **Écrans hors des barres système** : depuis Android 15, une app qui cible 35 ou plus est dessinée sous la barre d'état et la barre de navigation (« edge-to-edge »), sans dérogation possible quand elle cible 36. Aucun élément clé d'un écran ne se trouve sous ces barres : tableau de bord et menu latéral, écran d'alarme plein écran, écrans du menu (dont « Mise à jour »), connexion. Le fond sombre de l'écran passe sous les barres, pour que les icônes blanches de la barre d'état restent lisibles. Sur Android 14 et avant, rien ne change.
- **Clavier à la connexion** : le champ en cours de saisie (nom, mot de passe) reste au-dessus du clavier. Aucun code n'est nécessaire : les champs, centrés, tiennent au-dessus du clavier dès 360 × 640 dp. Limites mesurées sur l'AVD alarm_api36 : à 360 × 640 dp, le bouton « Connexion » passe sous le clavier, il faut le refermer ; à 360 × 500 dp (plus petit qu'un téléphone actuel), le mot de passe passe dessous. Non traité.
- **Retour prédictif** : avec Android 16, `onBackPressed()` n'est plus appelé. L'écran d'alarme bloque toujours le retour (INV-ANDROID-004). Menu latéral ouvert : le retour le ferme sans quitter le tableau de bord (`OnBackPressedCallback`, toutes versions d'Android : sur Android 11, il quittait le tableau de bord).
- **Écran verrouillé** (INV-ANDROID-702) : vérifié en cible 36, voir la couverture.
- **Mise à jour intégrée** (INV-ANDROID-705) : déclare `UPDATE_PACKAGES_WITHOUT_USER_ACTION`, voir INV-ANDROID-705.
- **Grands écrans** : orientation, cf INV-ANDROID-700.
- **Vérifié sans changement** :
  - **Service de premier plan `specialUse`** (INV-ANDROID-701) : les règles d'Android 15 ne le concernent pas. Le délai de 6 h vise `dataSync` et `mediaProcessing`, et l'interdiction de démarrer depuis `BOOT_COMPLETED` vise `dataSync`, `camera`, `mediaPlayback`, `phoneCall`, `mediaProjection` et `microphone`. `BootReceiver` (`BOOT_COMPLETED`, `MY_PACKAGE_REPLACED`) relance toujours la surveillance (INV-ANDROID-704) : constaté sur l'AVD alarm_api36 après un vrai redémarrage et après une vraie mise à jour.
  - **Notifications** : `POST_NOTIFICATIONS` (INV-ANDROID-703), inchangée.
  - **Focus audio** : Android 15 le réserve à l'app au premier plan ou à un service de premier plan. La sonnerie ne le demande pas (`MediaPlayer`, `USAGE_ALARM`).
  - **Android 15** : pas de `removeFirst`/`removeLast` ni d'API récente sur les listes dans `app/src/main` (recherche et `lintDebug`), pas de code natif (pas de contrainte 16 Ko), pas de `Configuration` utilisée pour la mise en page, pas de TLS 1.0/1.1, pas de `SYSTEM_ALERT_WINDOW`, pas de changement de Ne pas déranger. **Android 16** : pas de JobScheduler ni WorkManager côté app, pas de priorité de broadcast, `elegantTextHeight` et Bluetooth sans objet.
- **Avant de passer à targetSdk 37** : l'autorisation `ACCESS_LOCAL_NETWORK` sera obligatoire pour joindre les nœuds sur LAN ; un service de premier plan démarré en arrière-plan (redémarrage, push) ne pourra plus faire sonner sans l'autorisation d'alarme exacte ; la dérogation d'orientation (INV-ANDROID-700) disparaît. Le seuil de cible de l'installation sans confirmation (INV-ANDROID-705) monte à chaque Android : 34 ou plus sur Android 16, 35 ou plus sur Android 17 ; 36 convient aujourd'hui.
- **Couverture** : Espresso `SystemBarsTest` (haut et bas des vues clés comparés aux encarts des barres système de la fenêtre ; `connexion_clavier_ouvert_le_champ_saisi_reste_au_dessus` à 360 × 640 dp) et `LockScreenAlarmTest` (téléphone verrouillé par code, écran éteint, alarme reçue par le vrai service : bouton « Acquitter » visible sans déverrouiller, écran allumé, sonnerie). RED : `SystemBarsTest` 4/7 en échec avant le correctif ; `LockScreenAlarmTest` passe au rouge si la notification plein écran est retirée. Vérifications manuelles sur l'AVD alarm_api36, APK sans instrumentation, faux backend HTTP (2026-11-10) : installation neuve, code `1234`, écran éteint, alarme côté serveur → `AlarmActivity` au premier plan en 5 s, écran allumé, toujours verrouillé, `MediaPlayer` `USAGE_ALARM` en lecture ; vrai redémarrage → service relancé (premier plan, `specialUse`), aucune `ForegroundServiceStartNotAllowedException` ; mise à jour réelle, cf INV-ANDROID-705 ; tablette simulée 2560 × 1600 en paysage → portrait gardé. Suite complète : AVD alarm_repro (Android 11) : 119/119. AVD alarm_api36 (Android 16) : 119/119, sur trois exécutions du code final : 118/119, 117/119, 119/119 (machine très chargée). Les trois échecs (`test06`, `test22`, `test32` d'`AlarmE2ETest`, inchangés, repassent seuls) sont une synchronisation déjà présente : le test vérifie l'écran dès que l'IdlingResource a vu l'appel réseau, avant le rafraîchissement du tableau de bord (1 Hz). Pour la même raison, `AlarmMultiSiteTest.dashboard_et_notifications…` attend ce rafraîchissement, de façon bornée (assertion inchangée).
- **Non testé** : sur téléphone réel (aucun essai à ce jour) ; alarme reçue pendant le mode Doze ; surcouches constructeur (Samsung, Xiaomi) pour l'écran plein écran et les barres système ; tablette ou pliable réels.

### INV-ANDROID-709 [C] ✅ Autorisation « plein écran » refusée : bandeau rouge permanent sur le tableau de bord (2026-11-12)
Demande du 2026-11-12, après une alarme qui ne s'est pas ouverte en plein écran sur le téléphone du propriétaire (1.9.10, Android 15).
- **Règle** : Android 14+ (API 34), à **chaque** retour du tableau de bord au premier plan, l'app lit `NotificationManager.canUseFullScreenIntent()`.
  - `false` : bandeau rouge permanent en haut du tableau de bord, titre « Alarme plein écran désactivée », bouton « Autoriser le plein écran ». Le bouton ouvre le réglage d'Android `Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT` de l'app (`package:com.alarm.critical`).
  - `true` : pas de bandeau. Un bandeau affiché disparaît au retour suivant, par exemple en revenant du réglage.
  - Pas de bouton pour fermer le bandeau, pas de limite « une fois » : il revient tant que l'autorisation manque, et revient si elle est retirée plus tard. Alarme en cours ou non, d'astreinte ou non.
  - Android 13 et avant : l'autorisation est accordée à l'installation ; jamais de bandeau.
- **Logs** (AppLogger, catégorie `PleinEcran`) : bandeau affiché, bandeau retiré (autorisation accordée), appui sur le bouton. Une ligne par changement, pas une par retour au premier plan.
- La demande automatique d'une fois (`fsi_permission_asked`, INV-ANDROID-600) ne change pas.
- **Pourquoi** : sans cette autorisation, une alarme sur téléphone verrouillé n'est qu'une notification (INV-ANDROID-702). La demande automatique ne joue qu'une fois dans la vie de l'app : une autorisation retirée ensuite (par l'utilisateur, le système ou une mise à jour) passait inaperçue jusqu'à l'alarme manquée.
- **Couverture** : Espresso `FullScreenIntentBannerTest`. L'autorisation est vraiment retirée et rendue (`appops set … USE_FULL_SCREEN_INTENT deny|allow`), le réglage d'Android est stubbé par Espresso-Intents. Cas : autorisation refusée → bandeau, bouton → réglage de l'app ; vérifiée à chaque retour au premier plan (refusée → bandeau, accordée → plus de bandeau, retirée de nouveau → bandeau) ; accordée → jamais de bandeau ni de réglage ouvert. Les deux premiers sont ignorés avant Android 14. RED sur l'AVD alarm_api36, vues du bandeau sans comportement : 2 échecs sur 3 (bandeau `GONE`) ; GREEN 3/3. Essai sans instrumentation sur le même AVD (APK release, faux backend HTTP, 2026-11-12) : mise à jour en place depuis la 1.9.10, autorisation retirée → bandeau ; le bouton ouvre le vrai réglage d'Android ; autorisation accordée → retour sans bandeau, puis alarme sur téléphone verrouillé en plein écran en 5 s. Suite complète (123 tests) : AVD alarm_repro (Android 11) 123/123, dont les deux tests Android 14+ ignorés ; AVD alarm_api36 (Android 16) 122/123 sur deux exécutions, avec un échec différent à chaque fois. Ces deux tests n'affichent pas le bandeau, passent dans l'autre exécution et passent seuls (2/2) : `SystemBarsTest.tableau_de_bord_et_menu_lateral_hors_des_barres_systeme` (pixel blanc sous la barre d'état) et `AlarmE2ETest.test13`.
- **Non testé** : vrai téléphone ; Android 14 et 15 (aucun AVD) ; le texte du réglage d'Android, propre à chaque constructeur.

---

## 9. Tests et isolation

### INV-ANDROID-800 [C] ⚠️ Tests Espresso utilisent FakeApiService via ApiProvider.override()
`@Before` : `ApiProvider.override(FakeApiService())`. `@After` : `ApiProvider.reset()`. Aucun backend requis.
- **Pourquoi** : tests Android isolés du cluster. Pas besoin de Docker Compose. Gain énorme en vitesse et stabilité.
- **Couverture** : tous les 22 tests respectent.

### INV-ANDROID-801 [C] ⚠️ Tests préfèrent IdlingResources à Thread.sleep
`PollingIdlingResource(targetCalls=N)` notifié par `FakeApiService.pollingIdlingResource?.onApiCallComplete()` à chaque `getMyAlarms`. Espresso attend automatiquement.
- **Pourquoi** : déterministe, pas de flakiness. `Thread.sleep(5000)` peut passer ou échouer selon la charge CPU.
- **Exceptions documentées** : test10 (6s pour timing scénario), test15 (Thread.sleep entre pressHome et retour), test16 (6s pour 2 cycles refresh), test17 (10s pour détection auth failure). À minimiser.

### INV-ANDROID-802 [C] ⚠️ Pas de coordonnées (x, y) hardcodées pour les clics
Utiliser `onView(withId(R.id.xxx)).perform(click())`, jamais `uiDevice.click(x, y)`. Les rotations à `uiDevice.setOrientationLeft/Natural` sont OK (pas de coordonnées de layout).
- **Pourquoi** : résilience aux resolutions différentes (test peut tourner sur émulateurs 1080p ou 720p sans casser).

### INV-ANDROID-803 [C] ⚠️ Pas de MockK — uniquement FakeApiService écrit à la main
Problème connu : MockK casse sur Dalvik/ART dans ce projet (pas investigué en profondeur, décision CLAUDE.md). Utiliser un fake implémenté à la main, plus lisible et compatible.
- **Pourquoi** : fiabilité de la suite. Un mock qui crash en Dalvik = toute la suite rouge pour une mauvaise raison.

---

## Comment ajouter un invariant

1. Identifier la **règle business** (pas l'implémentation).
2. Numéroter avec le prochain ID libre dans la section.
3. Préciser :
    - Description (1 phrase claire)
    - **Pourquoi** (motivation business, pas technique)
    - **Couverture** : tests Espresso qui le couvrent (avec statut ⚠️ si partiel)
    - **Manque** : ce qui reste à tester pour passer ⚠️ → ✅
    - Criticité + statut.
4. Si ambigu, créer une entrée dans **❓ Questions restantes** et demander au propriétaire AVANT d'écrire des tests.
5. Commit : le catalogue fait partie de l'histoire du produit, pas un doc jetable.

## Comment supprimer un invariant

Si le business change (ex: on autorise le landscape), NE PAS supprimer l'invariant silencieusement :
1. PR qui modifie l'invariant avec justification commit.
2. Les tests associés doivent être supprimés DANS LE MÊME PR.
3. Le code doit être modifié DANS LE MÊME PR.

Sinon → tests orphelins qui verrouillent un comportement mort, ou invariants obsolètes qui désinforment la prochaine session IA.

---

## ❓ Questions restantes au propriétaire

Les questions ci-dessous sont des ambiguïtés rencontrées pendant la rédaction. À
trancher avant d'écrire des tests sur ces aires, sous peine de figer un
comportement non voulu (cf P1 de `docs/AI_STRATEGY.md`).

1. **POST_NOTIFICATIONS refusé par l'utilisateur (Android 13+)** : l'app continue à tourner mais aucune notification ne sort → full-screen intent ignoré → **alarme totalement muette**. Que doit-on faire ?
   - Option A : bandeau permanent "Notifications requises — l'app ne peut pas vous alerter" avec CTA vers les paramètres.
   - Option B : retenter la demande de permission à chaque ouverture de DashboardActivity.
   - Option C : fallback sur vibration continue + chip écran "ALARME en cours" au cas où l'utilisateur regarde quand même l'app.
   - Non clarifié aujourd'hui → **aucun invariant écrit sur ce sujet**.

2. **BootReceiver (INV-ANDROID-704 🐛)** : faut-il vraiment redémarrer le foreground service après reboot, ou le push FCM high-priority est-il considéré suffisant ? La doc Android dit "FCM peut contourner Doze après reboot à froid" mais c'est fragile (Google Play Services doit être ready). Décision = implémenter un BootReceiver ?

3. **Doze mode / App Standby** : pour les users en astreinte (foreground service actif), Doze ne devrait pas s'appliquer. Mais Android peut mettre l'app en "App Standby Bucket" si l'utilisateur ne l'ouvre pas pendant X jours. Le foreground service continue-t-il ? Y a-t-il un hardening à prévoir (requête de dispense de restriction batterie au user) ?

4. **`tokenRefreshIntervalMs = 12h` hardcodé** : cohérent avec INV-084 backend qui demande que tous les délais soient paramétrables via SystemConfig. Migrer vers une clé `SystemConfig.android_token_refresh_hours` ? Ou laisser côté client pour réduire le couplage ?

5. **AlarmActivity sans restriction d'orientation** : manifest AlarmActivity n'a pas `screenOrientation="portrait"`. Est-ce intentionnel (lock screen peut être en landscape sur certains devices) ou un oubli ?

6. **AlarmActivity re-launch pendant qu'une autre est déjà visible** : code actuel `alarm.id != alarmActivityLaunchedForId && !AlarmActivity.isVisible`. Si une 2e alarme arrive (ID différent) pendant qu'AlarmActivity affiche la 1ère → la 2e N'EST PAS affichée plein écran. L'utilisateur doit acquitter la 1ère pour voir la 2e. Est-ce voulu ? Ou devrait-on empiler / mettre à jour l'activité avec la dernière alarme ?

7. **Google Play Services absent** (devices sans Google ou firewall corporate) : FCM ne fonctionne pas → les users en mode veille ne reçoivent aucune alarme jusqu'à réouverture manuelle. Fallback ? Polling permanent pour les users non-astreinte aussi ? SMS côté backend ?

8. **Test `test15_alarmReceivedWhileInBackground`** : le `UiSelector().descriptionContains("Alarme Critique")` utilise l'ancien nom "Alarme Critique", alors que l'app s'appelle "Alarme Murgat" depuis le rebrand (cf CLAUDE.md). Le test passe quand même car il a un fallback via intent. À corriger pour éviter de figer l'ancien nom.

9. **Notification channel ID `alarm_critical_channel`** (code) vs nom d'app "Alarme Murgat" : l'ID technique reste `critical` — OK si on le documente. Mais faut-il migrer à `alarm_murgat_channel` pour la cohérence ? Attention à la migration (l'ancien channel peut rester en prefs utilisateur).

10. **Alarme sur téléphone déverrouillé et en cours d'utilisation (2026-11-12)** : Android affiche l'alarme en bandeau flottant (notification), pas en plein écran (constaté, cf INV-ANDROID-702). Le catalogue ne dit rien de ce cas : INV-ANDROID-001 vise l'écran verrouillé. Que doit faire l'app ?
   - Option A : rien de plus. C'est la règle d'Android : bandeau flottant et sonnerie, l'écran d'alarme s'ouvre à l'appui sur la notification.
   - Option B : quand une fenêtre de l'app est à l'écran (tableau de bord ou autre écran de l'app), l'app ouvre elle-même l'écran d'alarme. Android le permet à une app visible.
   - Option C : par-dessus n'importe quelle app. Il faut l'autorisation spéciale « Afficher par-dessus d'autres applis » (`SYSTEM_ALERT_WINDOW`), à demander à l'utilisateur. Avec elle, Android laisse le service ouvrir l'écran d'alarme depuis l'arrière-plan (à vérifier sur Android 15 et 16).
   - Non tranché → **aucun invariant écrit sur ce cas**.

---

## 📊 Backlog suggéré de fix et tests Android

Ordre recommandé pour les prochaines itérations (à arbitrer) :

| INV | Criticité | Complexité | Note |
|---|---|---|---|
| INV-ANDROID-704 | C | ★★ | Implémenter `BootReceiver` + permission `RECEIVE_BOOT_COMPLETED` + test avec simulation de boot. Résout un bug d'alarme manquée après reboot. |
| INV-ANDROID-003 | C | ★ | Ajouter test qui vérifie `audioManager.getStreamVolume(STREAM_ALARM)` après déclenchement. Trivial, renforcerait la suite. |
| INV-ANDROID-007 | C | ★ | Ajouter test qui vérifie `connectionLostSoundManager.isPlaying()` après `heartbeatLostAlarm=true`. |
| INV-ANDROID-600, 601 | C/H | ★★ | Tests unitaires sur `AlarmWakeUpHandler` (pas besoin de Firebase) + mock context. Cover FCM reception. |
| INV-ANDROID-107 | M | ★★ | Test qui vérifie bouton helpFab + intercepte l'Intent.ACTION_SEND (Espresso-Intents). |
| INV-ANDROID-404 | M | ★ | Test qui simule switch URL en session puis relance l'app → vérifier que index revient à 0. |
| (questions 1-9) | — | — | Trancher avec le propriétaire avant d'écrire des tests sur ces sujets. |

---

## Dernière mise à jour

- **2026-04-21** : création du document. Synthèse de la lecture du code `android/app/src/main/**` + des 22 tests Espresso `AlarmE2ETest.kt`. 58 invariants rédigés, 9 questions ouvertes. Inspiré du format `tests/INVARIANTS.md` (backend) pour homogénéité.
