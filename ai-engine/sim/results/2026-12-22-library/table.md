| case | off | on | pass |
|---|---|---|---|
| open-find-s0-t0 | 0 · 7.113 s, touches 0, visited 10, edges_left 1 | 0 · 7.613 s, touches 0, visited 8, edges_left 3 | pass |
| open-find-s0-t1 | 0 · 15.2 s, touches 0, visited 14, edges_left 1 | 0 · 15.714 s, touches 0, visited 15, edges_left 2 | pass |
| open-find-s1-t0 | 7054 · 66.618 s, touches 0, visited 30, edges_left 0 | 7054 · 113.121 s, touches 0, visited 46, edges_left 0 | fail: 1.70x the time |
| open-find-s1-t1 | 7054 · 65.809 s, touches 0, visited 35, edges_left 0 | 7054 · 148.419 s, touches 0, visited 44, edges_left 0 | fail: 2.26x the time |
| open-find-s2-t0 | 0 · 13.812 s, touches 0, visited 10, edges_left 2 | 0 · 15.014 s, touches 0, visited 11, edges_left 3 | pass |
| open-find-s2-t1 | 7054 · 80.112 s, touches 0, visited 44, edges_left 0 | 7054 · 111.937 s, touches 0, visited 55, edges_left 0 | fail: 1.40x the time |
| open-find-s3-t0 | 0 · 9.401 s, touches 0, visited 9, edges_left 1 | 0 · 10.125 s, touches 0, visited 10, edges_left 2 | pass |
| open-find-s3-t1 | 0 · 9.009 s, touches 0, visited 9, edges_left 1 | 0 · 9.822 s, touches 0, visited 8, edges_left 2 | pass |
| open-outside | 7054 · 102.805 s, touches 0, visited 63, edges_left 0 | 7054 · 163.33 s, touches 0, visited 85, edges_left 0 | fail: 1.59x the time |
| open-walled | 7024 · 0.115 s, touches 0, visited 0, edges_left 1 | 7050 · 8.727 s, touches 0, visited 1, edges_left 0 | fail: ended 7050, today 7024; 75.89x the time |
| open-wander-s0 | 0 · 60.115 s, touches 0, visited 68, edges_left 0 | 0 · 60.116 s, touches 0, visited 71, edges_left 0 | pass |
| open-explore-s0 | 0 · 20.908 s, touches 0, visited 16, edges_left 0 | 0 · 22.017 s, touches 0, visited 18, edges_left 0 | pass |
| open-wander-s1 | 0 · 60.201 s, touches 0, visited 60, edges_left 0 | 0 · 60.022 s, touches 0, visited 60, edges_left 1 | pass |
| open-explore-s1 | 0 · 18.229 s, touches 0, visited 12, edges_left 0 | 0 · 21.327 s, touches 0, visited 10, edges_left 0 | pass |
| boxes-find-s0-t0 | 0 · 41.902 s, touches 0, visited 24, edges_left 4 | 0 · 52.123 s, touches 0, visited 23, edges_left 5 | fail: 1.24x the time |
| boxes-find-s0-t1 | 7054 · 118.924 s, touches 0, visited 72, edges_left 0 | 7041 · 300.001 s, touches 0, visited 80, edges_left 1, **expected 0 / 7054 / 7050** | fail: ended 7041, today 7054; 2.52x the time |
| boxes-find-s1-t0 | 0 · 12.518 s, touches 0, visited 7, edges_left 4 | 0 · 13.204 s, touches 0, visited 7, edges_left 5 | pass |
| boxes-find-s1-t1 | 7054 · 66.506 s, touches 0, visited 39, edges_left 0 | 7054 · 184.336 s, touches 0, visited 61, edges_left 0 | fail: 2.77x the time |
| boxes-find-s2-t0 | 7050 · 66.025 s, touches 0, visited 49, edges_left 0 | 7050 · 134.218 s, touches 0, visited 50, edges_left 0 | fail: 2.03x the time |
| boxes-find-s2-t1 | 0 · 16.62 s, touches 0, visited 15, edges_left 3 | 0 · 14.414 s, touches 0, visited 15, edges_left 5 | pass |
| boxes-find-s3-t0 | 0 · 44.71 s, touches 0, visited 22, edges_left 2 | 0 · 55.921 s, touches 0, visited 39, edges_left 1 | fail: 1.25x the time |
| boxes-find-s3-t1 | 7052 · 46.293 s, touches 0, visited 13, **expected 7054 / 7050** | 7052 · 45.695 s, touches 0, visited 9, edges_left 7, **expected 7054 / 7050** | pass |
| boxes-outside | 7054 · 140.931 s, touches 0, visited 66, edges_left 0 | 7054 · 206.332 s, touches 0, visited 65, edges_left 0 | fail: 1.46x the time |
| boxes-walled | 7050 · 15.401 s, touches 0, visited 1, edges_left 0 | 7050 · 18.224 s, touches 0, visited 1, edges_left 0 | pass |
| boxes-wander-s0 | 0 · 60.106 s, touches 0, visited 59, edges_left 4 | 0 · 60.224 s, touches 0, visited 65, edges_left 4 | pass |
| boxes-explore-s0 | 0 · 63.125 s, touches 0, visited 48, edges_left 0 | 0 · 63.613 s, touches 0, visited 49, edges_left 0 | pass |
| boxes-wander-s1 | 0 · 60.112 s, touches 0, visited 52, edges_left 0 | 0 · 59.83 s, touches 0, visited 48, edges_left 1 | fail: visited 48 < 52 |
| boxes-explore-s1 | 0 · 24.911 s, touches 0, visited 27, edges_left 0 | 0 · 54.411 s, touches 0, visited 30, edges_left 0 | fail: 2.18x the time |
| room2-find-s0-t0 | 0 · 38.613 s, touches 0, visited 21, edges_left 5 | 0 · 84.017 s, touches 0, visited 41, edges_left 4 | fail: 2.18x the time |
| room2-find-s0-t1 | 0 · 52.205 s, touches 0, visited 32, edges_left 6 | 0 · 62.526 s, touches 0, visited 35, edges_left 5 | pass |
| room2-find-s1-t0 | 0 · 7.923 s, touches 0, visited 10, edges_left 2 | 0 · 8.524 s, touches 0, visited 10, edges_left 4 | pass |
| room2-find-s1-t1 | 7052 · 34.661 s, touches 0, visited 16, **expected 7054 / 7050** | 7041 · 300 s, touches 0, visited 124, edges_left 0, **expected 7054 / 7050** | fail: ended 7041, today 7052; 8.66x the time |
| room2-find-s2-t0 | 7054 · 162.7 s, touches 0, visited 111, edges_left 0 | 7054 · 262.147 s, touches 0, visited 108, edges_left 0 | fail: 1.61x the time |
| room2-find-s2-t1 | 0 · 71.327 s, touches 0, visited 55, edges_left 3 | 0 · 28.408 s, touches 0, visited 15, edges_left 4 | pass |
| room2-find-s3-t0 | 7054 · 102.511 s, touches 0, visited 48, edges_left 0 | 7054 · 257.235 s, touches 0, visited 83, edges_left 0 | fail: 2.51x the time |
| room2-find-s3-t1 | 7050 · 85.805 s, touches 0, visited 64, edges_left 0 | 7050 · 226.028 s, touches 0, visited 75, edges_left 0 | fail: 2.63x the time |
| room2-outside | 7054 · 199.512 s, touches 0, visited 128, edges_left 0 | 7041 · 300.001 s, touches 0, visited 34, edges_left 4, **expected 7054** | fail: ended 7041, today 7054; 1.50x the time |
| room2-walled | 7050 · 12.837 s, touches 0, visited 1, edges_left 0 | 7050 · 9.254 s, touches 0, visited 1, edges_left 0 | pass |
| room2-wander-s0 | 0 · 60.118 s, touches 0, visited 76, edges_left 3 | 0 · 60.308 s, touches 0, visited 53, edges_left 5 | fail: visited 53 < 76 |
| room2-explore-s0 | 7024 · 98.512 s, touches 0, visited 82, edges_left 4, **expected 0** | 0 · 261.228 s, touches 0, visited 115, edges_left 0 | fail: ended 0, today 7024; 2.65x the time |
| room2-wander-s1 | 0 · 60.105 s, touches 0, visited 72, edges_left 3 | 0 · 60.028 s, touches 0, visited 52, edges_left 2 | fail: visited 52 < 72 |
| room2-explore-s1 | 0 · 64.922 s, touches 0, visited 68, edges_left 0 | 0 · 152.338 s, touches 0, visited 90, edges_left 0 | fail: 2.35x the time |
