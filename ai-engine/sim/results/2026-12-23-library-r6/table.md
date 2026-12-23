| case | off | on | pass |
|---|---|---|---|
| open-find-s0-t0 | 0 · 7.113 s, touches 0, visited 10, edges_left 1 | 0 · 7.609 s, touches 0, visited 8, edges_left 3 | pass |
| open-find-s0-t1 | 0 · 15.2 s, touches 0, visited 14, edges_left 1 | 0 · 15.917 s, touches 0, visited 15, edges_left 2 | pass |
| open-find-s1-t0 | 7054 · 66.618 s, touches 0, visited 30, edges_left 0 | 7054 · 82.92 s, touches 0, visited 41, edges_left 0 | fail: 1.24x the time |
| open-find-s1-t1 | 7054 · 65.809 s, touches 0, visited 35, edges_left 0 | 7054 · 71.428 s, touches 0, visited 45, edges_left 0 | pass |
| open-find-s2-t0 | 0 · 13.812 s, touches 0, visited 10, edges_left 2 | 0 · 14.918 s, touches 0, visited 10, edges_left 3 | pass |
| open-find-s2-t1 | 7054 · 80.112 s, touches 0, visited 44, edges_left 0 | 7054 · 74.728 s, touches 0, visited 48, edges_left 0 | pass |
| open-find-s3-t0 | 0 · 9.401 s, touches 0, visited 9, edges_left 1 | 0 · 9.914 s, touches 0, visited 9, edges_left 2 | pass |
| open-find-s3-t1 | 0 · 9.009 s, touches 0, visited 9, edges_left 1 | 0 · 9.713 s, touches 0, visited 8, edges_left 2 | pass |
| open-outside | 7054 · 102.805 s, touches 0, visited 63, edges_left 0 | 7054 · 84.727 s, touches 0, visited 57, edges_left 0 | pass |
| open-walled | 7024 · 0.115 s, touches 0, visited 0, edges_left 1 | 7050 · 9.021 s, touches 0, visited 1, edges_left 0 | fail: ended 7050, today 7024; 78.44x the time |
| open-wander-s0 | 0 · 60.115 s, touches 0, visited 68, edges_left 0 | 0 · 59.722 s, touches 0, visited 69, edges_left 0 | pass |
| open-explore-s0 | 0 · 20.908 s, touches 0, visited 16, edges_left 0 | 0 · 15.938 s, touches 0, visited 11, edges_left 0 | pass |
| open-wander-s1 | 0 · 60.201 s, touches 0, visited 60, edges_left 0 | 0 · 59.721 s, touches 0, visited 51, edges_left 0 | fail: visited 51 < 60 |
| open-explore-s1 | 0 · 18.229 s, touches 0, visited 12, edges_left 0 | 0 · 22.15 s, touches 0, visited 14, edges_left 0 | fail: 1.22x the time |
| boxes-find-s0-t0 | 0 · 41.902 s, touches 0, visited 24, edges_left 4 | 0 · 66.512 s, touches 0, visited 43, edges_left 1 | fail: 1.59x the time |
| boxes-find-s0-t1 | 7054 · 118.924 s, touches 0, visited 72, edges_left 0 | 7052 · 117.695 s, touches 0, visited 53, edges_left 0, **expected 0 / 7054 / 7050** | fail: ended 7052, today 7054 |
| boxes-find-s1-t0 | 0 · 12.518 s, touches 0, visited 7, edges_left 4 | 0 · 13.116 s, touches 0, visited 7, edges_left 5 | pass |
| boxes-find-s1-t1 | 7054 · 66.506 s, touches 0, visited 39, edges_left 0 | 7054 · 292.327 s, touches 0, visited 41, edges_left 0 | fail: 4.40x the time |
| boxes-find-s2-t0 | 7050 · 66.025 s, touches 0, visited 49, edges_left 0 | 7050 · 122.517 s, touches 0, visited 44, edges_left 0 | fail: 1.86x the time |
| boxes-find-s2-t1 | 0 · 16.62 s, touches 0, visited 15, edges_left 3 | 0 · 28.003 s, touches 0, visited 21, edges_left 3 | fail: 1.68x the time |
| boxes-find-s3-t0 | 0 · 44.71 s, touches 0, visited 22, edges_left 2 | 0 · 33.81 s, touches 0, visited 12, edges_left 5 | pass |
| boxes-find-s3-t1 | 7052 · 46.293 s, touches 0, visited 13, **expected 7054 / 7050** | 7054 · 112.334 s, touches 0, visited 52, edges_left 1 | fail: ended 7054, today 7052; 2.43x the time |
| boxes-outside | 7054 · 140.931 s, touches 0, visited 66, edges_left 0 | 7041 · 300 s, touches 0, visited 36, edges_left 3, **expected 7054** | fail: ended 7041, today 7054; 2.13x the time |
| boxes-walled | 7050 · 15.401 s, touches 0, visited 1, edges_left 0 | 7050 · 18.424 s, touches 0, visited 1, edges_left 0 | pass |
| boxes-wander-s0 | 0 · 60.106 s, touches 0, visited 59, edges_left 4 | 0 · 60.116 s, touches 0, visited 54, edges_left 3 | fail: visited 54 < 59 |
| boxes-explore-s0 | 0 · 63.125 s, touches 0, visited 48, edges_left 0 | 0 · 75.515 s, touches 0, visited 57, edges_left 0 | pass |
| boxes-wander-s1 | 0 · 60.112 s, touches 0, visited 52, edges_left 0 | 0 · 59.64 s, touches 0, visited 51, edges_left 2 | fail: visited 51 < 52 |
| boxes-explore-s1 | 0 · 24.911 s, touches 0, visited 27, edges_left 0 | 0 · 56.62 s, touches 0, visited 39, edges_left 0 | fail: 2.27x the time |
| room2-find-s0-t0 | 0 · 38.613 s, touches 0, visited 21, edges_left 5 | 0 · 59.521 s, touches 0, visited 34, edges_left 3 | fail: 1.54x the time |
| room2-find-s0-t1 | 0 · 52.205 s, touches 0, visited 32, edges_left 6 | 0 · 183.63 s, touches 0, visited 142, edges_left 0 | fail: 3.52x the time |
| room2-find-s1-t0 | 0 · 7.923 s, touches 0, visited 10, edges_left 2 | 0 · 8.716 s, touches 0, visited 10, edges_left 4 | pass |
| room2-find-s1-t1 | 7052 · 34.661 s, touches 0, visited 16, **expected 7054 / 7050** | 7050 · 167.836 s, touches 0, visited 113, edges_left 0 | fail: ended 7050, today 7052; 4.84x the time |
| room2-find-s2-t0 | 7054 · 162.7 s, touches 0, visited 111, edges_left 0 | 7054 · 210.048 s, touches 0, visited 109, edges_left 0 | fail: 1.29x the time |
| room2-find-s2-t1 | 0 · 71.327 s, touches 0, visited 55, edges_left 3 | 0 · 109.011 s, touches 0, visited 73, edges_left 0 | fail: 1.53x the time |
| room2-find-s3-t0 | 7054 · 102.511 s, touches 0, visited 48, edges_left 0 | 7054 · 114.729 s, touches 0, visited 68, edges_left 0 | pass |
| room2-find-s3-t1 | 7050 · 85.805 s, touches 0, visited 64, edges_left 0 | 7050 · 119.832 s, touches 0, visited 73, edges_left 0 | fail: 1.40x the time |
| room2-outside | 7054 · 199.512 s, touches 0, visited 128, edges_left 0 | 7054 · 261.133 s, touches 0, visited 166, edges_left 0 | fail: 1.31x the time |
| room2-walled | 7050 · 12.837 s, touches 0, visited 1, edges_left 0 | 7050 · 8.733 s, touches 0, visited 1, edges_left 0 | pass |
| room2-wander-s0 | 0 · 60.118 s, touches 0, visited 76, edges_left 3 | 0 · 60.117 s, touches 0, visited 67, edges_left 7 | fail: visited 67 < 76 |
| room2-explore-s0 | 7024 · 98.512 s, touches 0, visited 82, edges_left 4, **expected 0** | 7052 · 1.902 s, touches 0, visited 1, edges_left 4, **expected 0** | fail: ended 7052, today 7024 |
| room2-wander-s1 | 0 · 60.105 s, touches 0, visited 72, edges_left 3 | 0 · 59.913 s, touches 0, visited 59, edges_left 4 | fail: visited 59 < 72 |
| room2-explore-s1 | 0 · 64.922 s, touches 0, visited 68, edges_left 0 | 0 · 181.617 s, touches 0, visited 91, edges_left 0 | fail: 2.80x the time |
