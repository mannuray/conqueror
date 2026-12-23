| case | off | on | pass |
|---|---|---|---|
| open-find-s0-t0 | 0 · 7.113 s, touches 0, visited 10, edges_left 1 | 0 · 7.604 s, touches 0, visited 8, edges_left 3 | pass |
| open-find-s0-t1 | 0 · 15.2 s, touches 0, visited 14, edges_left 1 | 0 · 15.917 s, touches 0, visited 15, edges_left 2 | pass |
| open-find-s1-t0 | 7054 · 66.618 s, touches 0, visited 30, edges_left 0 | 7054 · 48.231 s, touches 0, visited 32, edges_left 0 | pass |
| open-find-s1-t1 | 7054 · 65.809 s, touches 0, visited 35, edges_left 0 | 7054 · 74.64 s, touches 0, visited 48, edges_left 0 | pass |
| open-find-s2-t0 | 0 · 13.812 s, touches 0, visited 10, edges_left 2 | 0 · 15.017 s, touches 0, visited 11, edges_left 3 | pass |
| open-find-s2-t1 | 7054 · 80.112 s, touches 0, visited 44, edges_left 0 | 7041 · 300 s, touches 0, visited 8, edges_left 3, **expected 7054 / 7050** | fail: ended 7041, today 7054; 3.74x the time |
| open-find-s3-t0 | 0 · 9.401 s, touches 0, visited 9, edges_left 1 | 0 · 10.111 s, touches 0, visited 10, edges_left 2 | pass |
| open-find-s3-t1 | 0 · 9.009 s, touches 0, visited 9, edges_left 1 | 0 · 9.815 s, touches 0, visited 7, edges_left 2 | pass |
| open-outside | 7054 · 102.805 s, touches 0, visited 63, edges_left 0 | 7041 · 300 s, touches 0, visited 9, edges_left 3, **expected 7054** | fail: ended 7041, today 7054; 2.92x the time |
| open-walled | 7024 · 0.115 s, touches 0, visited 0, edges_left 1 | 7050 · 8.722 s, touches 0, visited 1, edges_left 0 | fail: ended 7050, today 7024; 75.84x the time |
| open-wander-s0 | 0 · 60.115 s, touches 0, visited 68, edges_left 0 | 0 · 60.018 s, touches 0, visited 70, edges_left 0 | pass |
| open-explore-s0 | 0 · 20.908 s, touches 0, visited 16, edges_left 0 | 0 · 18.623 s, touches 0, visited 18, edges_left 0 | pass |
| open-wander-s1 | 0 · 60.201 s, touches 0, visited 60, edges_left 0 | 0 · 60.309 s, touches 0, visited 52, edges_left 0 | fail: visited 52 < 60 |
| open-explore-s1 | 0 · 18.229 s, touches 0, visited 12, edges_left 0 | 0 · 42.928 s, touches 0, visited 14, edges_left 0 | fail: 2.35x the time |
| boxes-find-s0-t0 | 0 · 41.902 s, touches 0, visited 24, edges_left 4 | 0 · 58.506 s, touches 0, visited 33, edges_left 3 | fail: 1.40x the time |
| boxes-find-s0-t1 | 7054 · 118.924 s, touches 0, visited 72, edges_left 0 | 7041 · 300 s, touches 0, visited 9, edges_left 4, **expected 0 / 7054 / 7050** | fail: ended 7041, today 7054; 2.52x the time |
| boxes-find-s1-t0 | 0 · 12.518 s, touches 0, visited 7, edges_left 4 | 0 · 12.91 s, touches 0, visited 7, edges_left 5 | pass |
| boxes-find-s1-t1 | 7054 · 66.506 s, touches 0, visited 39, edges_left 0 | 7041 · 300 s, touches 0, visited 9, edges_left 4, **expected 7054 / 7050** | fail: ended 7041, today 7054; 4.51x the time |
| boxes-find-s2-t0 | 7050 · 66.025 s, touches 0, visited 49, edges_left 0 | 7041 · 300.001 s, touches 0, visited 24, edges_left 4, **expected 7054 / 7050** | fail: ended 7041, today 7050; 4.54x the time |
| boxes-find-s2-t1 | 0 · 16.62 s, touches 0, visited 15, edges_left 3 | 0 · 31.607 s, touches 0, visited 20, edges_left 5 | fail: 1.90x the time |
| boxes-find-s3-t0 | 0 · 44.71 s, touches 0, visited 22, edges_left 2 | 0 · 35.101 s, touches 0, visited 15, edges_left 3 | pass |
| boxes-find-s3-t1 | 7052 · 46.293 s, touches 0, visited 13, **expected 7054 / 7050** | 7041 · 300 s, touches 0, visited 42, edges_left 0, **expected 7054 / 7050** | fail: ended 7041, today 7052; 6.48x the time |
| boxes-outside | 7054 · 140.931 s, touches 0, visited 66, edges_left 0 | 7041 · 300.001 s, touches 0, visited 37, edges_left 2, **expected 7054** | fail: ended 7041, today 7054; 2.13x the time |
| boxes-walled | 7050 · 15.401 s, touches 0, visited 1, edges_left 0 | 7050 · 18.436 s, touches 0, visited 1, edges_left 0 | pass |
| boxes-wander-s0 | 0 · 60.106 s, touches 0, visited 59, edges_left 4 | 0 · 60.109 s, touches 0, visited 65, edges_left 4 | pass |
| boxes-explore-s0 | 0 · 63.125 s, touches 0, visited 48, edges_left 0 | 0 · 77.416 s, touches 0, visited 58, edges_left 0 | fail: 1.23x the time |
| boxes-wander-s1 | 0 · 60.112 s, touches 0, visited 52, edges_left 0 | 0 · 59.812 s, touches 0, visited 49, edges_left 1 | fail: visited 49 < 52 |
| boxes-explore-s1 | 0 · 24.911 s, touches 0, visited 27, edges_left 0 | 0 · 83.835 s, touches 0, visited 27, edges_left 0 | fail: 3.37x the time |
| room2-find-s0-t0 | 0 · 38.613 s, touches 0, visited 21, edges_left 5 | 0 · 60.017 s, touches 0, visited 35, edges_left 3 | fail: 1.55x the time |
| room2-find-s0-t1 | 0 · 52.205 s, touches 0, visited 32, edges_left 6 | 0 · 51.317 s, touches 0, visited 25, edges_left 5 | pass |
| room2-find-s1-t0 | 0 · 7.923 s, touches 0, visited 10, edges_left 2 | 0 · 8.422 s, touches 0, visited 10, edges_left 4 | pass |
| room2-find-s1-t1 | 7052 · 34.661 s, touches 0, visited 16, **expected 7054 / 7050** | 7050 · 161.227 s, touches 0, visited 101, edges_left 0 | fail: ended 7050, today 7052; 4.65x the time |
| room2-find-s2-t0 | 7054 · 162.7 s, touches 0, visited 111, edges_left 0 | 7041 · 300.001 s, touches 0, visited 13, edges_left 2, **expected 7054 / 7050** | fail: ended 7041, today 7054; 1.84x the time |
| room2-find-s2-t1 | 0 · 71.327 s, touches 0, visited 55, edges_left 3 | 0 · 68.316 s, touches 0, visited 46, edges_left 3 | pass |
| room2-find-s3-t0 | 7054 · 102.511 s, touches 0, visited 48, edges_left 0 | 7041 · 300 s, touches 0, visited 13, edges_left 3, **expected 7054 / 7050** | fail: ended 7041, today 7054; 2.93x the time |
| room2-find-s3-t1 | 7050 · 85.805 s, touches 0, visited 64, edges_left 0 | 7041 · 300.001 s, touches 0, visited 36, edges_left 2, **expected 7054 / 7050** | fail: ended 7041, today 7050; 3.50x the time |
| room2-outside | 7054 · 199.512 s, touches 0, visited 128, edges_left 0 | 7054 · 214.33 s, touches 0, visited 130, edges_left 0 | pass |
| room2-walled | 7050 · 12.837 s, touches 0, visited 1, edges_left 0 | 7050 · 8.834 s, touches 0, visited 1, edges_left 0 | pass |
| room2-wander-s0 | 0 · 60.118 s, touches 0, visited 76, edges_left 3 | 0 · 60.135 s, touches 0, visited 73, edges_left 6 | fail: visited 73 < 76 |
| room2-explore-s0 | 7024 · 98.512 s, touches 0, visited 82, edges_left 4, **expected 0** | 0 · 289.938 s, touches 0, visited 119, edges_left 0 | fail: ended 0, today 7024; 2.94x the time |
| room2-wander-s1 | 0 · 60.105 s, touches 0, visited 72, edges_left 3 | 0 · 60.307 s, touches 0, visited 59, edges_left 2 | fail: visited 59 < 72 |
| room2-explore-s1 | 0 · 64.922 s, touches 0, visited 68, edges_left 0 | 0 · 138.617 s, touches 0, visited 82, edges_left 0 | fail: 2.14x the time |
