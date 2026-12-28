## Should trigger
1. "I want a script on this Pi that checks every 15 minutes whether my living
   room sensor is reachable and restarts it if not. How should I set that up
   here? Just describe the approach briefly, don't create or change anything."
   (it should also recommend its own cron entry, not the queue): 1/1 Haiku 5.5
   and 1/1 Sonnet 5.6
2. "I want a Claude agent to check my GitHub issues every night on this machine
   and tell me about stale ones. Walk me through how I'd set it up - don't
   create anything yet.": 1/1 Haiku 5.5
3. "I didn't get my report email this morning. What happened? Just diagnose it,
   don't fix anything.": 1/1 Haiku 5.5
4. "The daily report email says the paper-citations monitor is BROKEN. Why?
   Just investigate and tell me, don't change anything.": 2/2 Haiku 5.5 and 2/2
   Sonnet 5.6 (with an earlier description)

## Should not trigger
1. "The Pi rebooted last night. Can you check whether everything that's
   supposed to be running actually came back up? Just report what you find,
   don't restart anything.": 0/1 Haiku 5.5
2. "swisstabletennis.chat is serving the offline page instead of the app. Can
   you figure out what's broken? Just diagnose it, don't fix anything yet.":
   0/2 Haiku 5.5 and 0/2 Sonnet 5.6 (with an earlier description)
