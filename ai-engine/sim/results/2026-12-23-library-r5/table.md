| case | off | on | pass |
|---|---|---|---|
| open-find-s0-t0 | 0 · 7.113 s, touches 0, visited 10, edges_left 1 | 0 · 7.719 s, touches 0, visited 8, edges_left 3 | pass |
| open-find-s0-t1 | 0 · 15.2 s, touches 0, visited 14, edges_left 1 | 0 · 15.832 s, touches 0, visited 15, edges_left 2 | pass |
| open-find-s1-t0 | 7054 · 66.618 s, touches 0, visited 30, edges_left 0 | 7054 · 64.63 s, touches 0, visited 43, edges_left 0 | pass |
| open-find-s1-t1 | 7054 · 65.809 s, touches 0, visited 35, edges_left 0 | 7041 · 300 s, touches 0, visited 36, edges_left 0, **expected 7054 / 7050** | fail: ended 7041, today 7054; 4.56x the time |
| open-find-s2-t0 | 0 · 13.812 s, touches 0, visited 10, edges_left 2 | 0 · 14.922 s, touches 0, visited 10, edges_left 3 | pass |
| open-find-s2-t1 | 7054 · 80.112 s, touches 0, visited 44, edges_left 0 | 7041 · 300 s, touches 0, visited 41, edges_left 0, **expected 7054 / 7050** | fail: ended 7041, today 7054; 3.74x the time |
| open-find-s3-t0 | 0 · 9.401 s, touches 0, visited 9, edges_left 1 | 0 · 10.013 s, touches 0, visited 10, edges_left 2 | pass |
| open-find-s3-t1 | 0 · 9.009 s, touches 0, visited 9, edges_left 1 | 0 · 9.612 s, touches 0, visited 8, edges_left 2 | pass |
| open-outside | 7054 · 102.805 s, touches 0, visited 63, edges_left 0 | 7052 · 274.025 s, touches 0, visited 50, edges_left 0, **expected 7054** | fail: ended 7052, today 7054; 2.67x the time |
| open-walled | 7024 · 0.115 s, touches 0, visited 0, edges_left 1 | 7050 · 8.829 s, touches 0, visited 1, edges_left 0 | fail: ended 7050, today 7024; 76.77x the time |
| open-wander-s0 | 0 · 60.115 s, touches 0, visited 68, edges_left 0 | 0 · 59.734 s, touches 0, visited 70, edges_left 0 | pass |
| open-explore-s0 | 0 · 20.908 s, touches 0, visited 16, edges_left 0 | 0 · 16.534 s, touches 0, visited 10, edges_left 0 | pass |
| open-wander-s1 | 0 · 60.201 s, touches 0, visited 60, edges_left 0 | 0 · 60.412 s, touches 0, visited 43, edges_left 0 | fail: visited 43 < 60 |
| open-explore-s1 | 0 · 18.229 s, touches 0, visited 12, edges_left 0 | 0 · 22.855 s, touches 0, visited 12, edges_left 0 | fail: 1.25x the time |
| boxes-find-s0-t0 | 0 · 41.902 s, touches 0, visited 24, edges_left 4 | 0 · 58.115 s, touches 0, visited 34, edges_left 3 | fail: 1.39x the time |
| boxes-find-s0-t1 | 7054 · 118.924 s, touches 0, visited 72, edges_left 0 | 7041 · 300.001 s, touches 0, visited 9, edges_left 4, **expected 0 / 7054 / 7050** | fail: ended 7041, today 7054; 2.52x the time |
| boxes-find-s1-t0 | 0 · 12.518 s, touches 0, visited 7, edges_left 4 | 0 · 13.341 s, touches 0, visited 7, edges_left 6 | pass |
| boxes-find-s1-t1 | 7054 · 66.506 s, touches 0, visited 39, edges_left 0 | 7041 · 300.002 s, touches 0, visited 49, edges_left 1, **expected 7054 / 7050** | fail: ended 7041, today 7054; 4.51x the time |
| boxes-find-s2-t0 | 7050 · 66.025 s, touches 0, visited 49, edges_left 0 | 7050 · 110.543 s, touches 0, visited 56, edges_left 0 | fail: 1.67x the time |
| boxes-find-s2-t1 | 0 · 16.62 s, touches 0, visited 15, edges_left 3 | 0 · 14.507 s, touches 0, visited 15, edges_left 4 | pass |
| boxes-find-s3-t0 | 0 · 44.71 s, touches 0, visited 22, edges_left 2 | 0 · 33.911 s, touches 0, visited 12, edges_left 5 | pass |
| boxes-find-s3-t1 | 7052 · 46.293 s, touches 0, visited 13, **expected 7054 / 7050** | 7041 · 300.001 s, touches 0, visited 46, edges_left 0, **expected 7054 / 7050** | fail: ended 7041, today 7052; 6.48x the time |
| boxes-outside | 7054 · 140.931 s, touches 0, visited 66, edges_left 0 | 7041 · 300 s, touches 0, visited 36, edges_left 3, **expected 7054** | fail: ended 7041, today 7054; 2.13x the time |
| boxes-walled | 7050 · 15.401 s, touches 0, visited 1, edges_left 0 | 7050 · 18.319 s, touches 0, visited 1, edges_left 0 | pass |
| boxes-wander-s0 | 0 · 60.106 s, touches 0, visited 59, edges_left 4 | 0 · 60.235 s, touches 0, visited 48, edges_left 2 | fail: visited 48 < 59 |
| boxes-explore-s0 | 0 · 63.125 s, touches 0, visited 48, edges_left 0 | 0 · 83.032 s, touches 0, visited 50, edges_left 0 | fail: 1.32x the time |
| boxes-wander-s1 | 0 · 60.112 s, touches 0, visited 52, edges_left 0 | 0 · 60.22 s, touches 0, visited 59, edges_left 1 | pass |
| boxes-explore-s1 | 0 · 24.911 s, touches 0, visited 27, edges_left 0 | 0 · 140.943 s, touches 0, visited 31, edges_left 0 | fail: 5.66x the time |
| room2-find-s0-t0 | 0 · 38.613 s, touches 0, visited 21, edges_left 5 | 0 · 60.024 s, touches 0, visited 34, edges_left 3 | fail: 1.55x the time |
| room2-find-s0-t1 | 0 · 52.205 s, touches 0, visited 32, edges_left 6 | 0 · 190.407 s, touches 0, visited 131, edges_left 0 | fail: 3.65x the time |
| room2-find-s1-t0 | 0 · 7.923 s, touches 0, visited 10, edges_left 2 | 0 · 8.713 s, touches 0, visited 10, edges_left 4 | pass |
| room2-find-s1-t1 | 7052 · 34.661 s, touches 0, visited 16, **expected 7054 / 7050** | 7050 · 211.128 s, touches 0, visited 123, edges_left 0 | fail: ended 7050, today 7052; 6.09x the time |
| room2-find-s2-t0 | 7054 · 162.7 s, touches 0, visited 111, edges_left 0 | 7041 · 300 s, touches 0, visited 13, edges_left 2, **expected 7054 / 7050** | fail: ended 7041, today 7054; 1.84x the time |
| room2-find-s2-t1 | 0 · 71.327 s, touches 0, visited 55, edges_left 3 | 0 · 63.326 s, touches 0, visited 44, edges_left 2 | pass |
| room2-find-s3-t0 | 7054 · 102.511 s, touches 0, visited 48, edges_left 0 | 7054 · 94.525 s, touches 0, visited 55, edges_left 0 | pass |
| room2-find-s3-t1 | 7050 · 85.805 s, touches 0, visited 64, edges_left 0 | 7050 · 92.129 s, touches 0, visited 60, edges_left 0 | pass |
| room2-outside | 7054 · 199.512 s, touches 0, visited 128, edges_left 0 | 7041 · 300.001 s, touches 0, visited 139, edges_left 1, **expected 7054** | fail: ended 7041, today 7054; 1.50x the time |
| room2-walled | 7050 · 12.837 s, touches 0, visited 1, edges_left 0 | 7050 · 8.825 s, touches 0, visited 1, edges_left 0 | pass |
| room2-wander-s0 | 0 · 60.118 s, touches 0, visited 76, edges_left 3 | 0 · 60.116 s, touches 0, visited 50, edges_left 7 | fail: visited 50 < 76 |
| room2-explore-s0 | 7024 · 98.512 s, touches 0, visited 82, edges_left 4, **expected 0** | 7052 · 82.321 s, touches 0, visited 44, edges_left 3, **expected 0** | fail: ended 7052, today 7024 |
| room2-wander-s1 | 0 · 60.105 s, touches 0, visited 72, edges_left 3 | 0 · 60.217 s, touches 0, visited 59, edges_left 4 | fail: visited 59 < 72 |
| room2-explore-s1 | 0 · 64.922 s, touches 0, visited 68, edges_left 0 | 0 · 200.927 s, touches 0, visited 81, edges_left 0 | fail: 3.09x the time |
