| case | off | on | pass |
|---|---|---|---|
| open-find-s0-t0 | 0 · 7.1 s, touches 0, visited 10, edges_left 1, 3 runs | 0 · 7.7 s, touches 0, visited 8, edges_left 3, 3 runs | pass |
| open-find-s0-t1 | 0 · 15.1 s, touches 0, visited 15, edges_left 1, 3 runs | 0 · 15.9 s, touches 0, visited 15, edges_left 2, 3 runs | pass |
| open-find-s1-t0 | 7054 · 68.3 s, touches 0, visited 32, edges_left 0, 3 runs | 7054 · 62.2 s, touches 0, visited 30, edges_left 0, 3 runs | pass |
| open-find-s1-t1 | 7054 · 62.9 s, touches 0, visited 36, edges_left 0, 3 runs | 7054 · 78.3 s, touches 0, visited 36, edges_left 0, 3 runs | fail: 1.24x the time |
| open-find-s2-t0 | 0 · 13.9 s, touches 0, visited 10, edges_left 2, 3 runs | 0 · 14.9 s, touches 0, visited 10, edges_left 3, 3 runs | pass |
| open-find-s2-t1 | 7054 · 86.1 s, touches 0, visited 43, edges_left 0, 3 runs | 7054 · 87.5 s, touches 0, visited 43, edges_left 0, 3 runs | pass |
| open-find-s3-t0 | 0 · 9.4 s, touches 0, visited 9, edges_left 1, 3 runs | 0 · 10.0 s, touches 0, visited 10, edges_left 2, 3 runs | pass |
| open-find-s3-t1 | 0 · 9.1 s, touches 0, visited 9, edges_left 1, 3 runs | 0 · 9.5 s, touches 0, visited 8, edges_left 2, 3 runs | pass |
| open-outside | 7054 · 108.0 s, touches 0, visited 67, edges_left 0, 3 runs | 7054 · 122.9 s, touches 0, visited 65, edges_left 0, 3 runs | pass |
| open-walled | 7024 · 0.1 s, touches 0, visited 0, edges_left 1, 3 runs | 7050 · 8.7 s, touches 0, visited 1, edges_left 0, 3 runs | fail: ended 7050, today 7024; 87.00x the time |
| open-wander-s0 | 0 · 60.1 s, touches 0, visited 71, edges_left 0, 3 runs | 0 · 59.7 s, touches 0, visited 70, edges_left 0, 3 runs | fail: visited 70 < 71 |
| open-explore-s0 | 0 · 14.3 s, touches 0, visited 10, edges_left 0, 3 runs | 0 · 12.8 s, touches 0, visited 8, edges_left 0, 3 runs | pass |
| open-wander-s1 | 0 · 60.1 s, touches 0, visited 53, edges_left 0, 3 runs | 0 · 60.0 s, touches 0, visited 44, edges_left 0, 3 runs | fail: visited 44 < 53 |
| open-explore-s1 | 0 · 14.2 s, touches 0, visited 13, edges_left 0, 3 runs | 0 · 21.3 s, touches 0, visited 10, edges_left 0, 3 runs | fail: 1.50x the time |
| boxes-find-s0-t0 | 0 · 42.4 s, touches 0, visited 21, edges_left 4, 3 runs | 0 · 50.1 s, touches 0, visited 21, edges_left 5, 3 runs | pass |
| boxes-find-s0-t1 | 7054 · 110.1 s, touches 0, visited 71, edges_left 0, 3 runs | 7054 · 160.5 s, touches 0, visited 70, edges_left 0, 3 runs | fail: 1.46x the time |
| boxes-find-s1-t0 | 0 · 12.5 s, touches 0, visited 7, edges_left 4, 3 runs | 0 · 13.4 s, touches 0, visited 7, edges_left 5, 3 runs | pass |
| boxes-find-s1-t1 | 7054 · 75.5 s, touches 0, visited 40, edges_left 0, 3 runs | 7054 · 117.9 s, touches 0, visited 42, edges_left 0, 3 runs | fail: 1.56x the time |
| boxes-find-s2-t0 | 7050 · 63.1 s, touches 0, visited 49, edges_left 0, 3 runs | 7050 · 86.9 s, touches 0, visited 39, edges_left 0, 3 runs | fail: 1.38x the time |
| boxes-find-s2-t1 | 0 · 14.4 s, touches 0, visited 15, edges_left 3, 3 runs | 0 · 28.0 s, touches 0, visited 19, edges_left 3, 3 runs | fail: 1.94x the time |
| boxes-find-s3-t0 | 0 · 45.7 s, touches 0, visited 29, edges_left 2, 3 runs | 0 · 29.0 s, touches 0, visited 12, edges_left 5, 3 runs | pass |
| boxes-find-s3-t1 | 7054 · 90.6 s, touches 0, visited 47, edges_left 0, 3 runs | 7054 · 72.4 s, touches 0, visited 42, edges_left 0, 3 runs | pass |
| boxes-outside | 7054 · 118.8 s, touches 0, visited 69, edges_left 0, 3 runs | 7024 · 72.2 s, touches 0, visited 15, edges_left 4, 3 runs, **expected 7054** | fail: ended 7024, today 7054 |
| boxes-walled | 7050 · 15.7 s, touches 0, visited 1, edges_left 0, 3 runs | 7050 · 18.6 s, touches 0, visited 1, edges_left 0, 3 runs | pass |
| boxes-wander-s0 | 0 · 60.1 s, touches 0, visited 61, edges_left 4, 3 runs | 0 · 60.2 s, touches 0, visited 59, edges_left 3, 3 runs | fail: visited 59 < 61 |
| boxes-explore-s0 | 0 · 69.6 s, touches 0, visited 60, edges_left 0, 3 runs | 0 · 69.0 s, touches 0, visited 56, edges_left 0, 3 runs | pass |
| boxes-wander-s1 | 0 · 60.1 s, touches 0, visited 52, edges_left 1, 3 runs | 0 · 59.9 s, touches 0, visited 48, edges_left 1, 3 runs | fail: visited 48 < 52 |
| boxes-explore-s1 | 0 · 25.9 s, touches 0, visited 22, edges_left 0, 3 runs | 0 · 39.2 s, touches 0, visited 37, edges_left 0, 3 runs | fail: 1.51x the time |
| room2-find-s0-t0 | 0 · 43.3 s, touches 0, visited 25, edges_left 5, 3 runs | 0 · 46.6 s, touches 0, visited 19, edges_left 3, 3 runs | pass |
| room2-find-s0-t1 | 0 · 52.2 s, touches 0, visited 32, edges_left 5, 3 runs | 0 · 74.9 s, touches 0, visited 26, edges_left 5, 3 runs | fail: 1.43x the time |
| room2-find-s1-t0 | 0 · 7.7 s, touches 0, visited 10, edges_left 2, 3 runs | 0 · 8.5 s, touches 0, visited 10, edges_left 4, 3 runs | pass |
| room2-find-s1-t1 | 7052 · 23.1 s, touches 0, visited 8, edges_left 0, 3 runs, **expected 7054 / 7050** | 7052 · 12.9 s, touches 0, visited 1, edges_left 2, 3 runs, **expected 7054 / 7050** | pass |
| room2-find-s2-t0 | 7054 · 142.5 s, touches 0, visited 108, edges_left 0, 3 runs | 7054 · 202.6 s, touches 0, visited 95, edges_left 0, 3 runs | fail: 1.42x the time |
| room2-find-s2-t1 | 0 · 75.4 s, touches 0, visited 52, edges_left 3, 3 runs | 7052 · 83.9 s, touches 0, visited 33, edges_left 3, 3 runs, **expected 0 / 7054 / 7050** | fail: ended 7052, today 0 |
| room2-find-s3-t0 | 7054 · 105.4 s, touches 0, visited 69, edges_left 0, 3 runs | 7054 · 114.5 s, touches 0, visited 58, edges_left 0, 3 runs | pass |
| room2-find-s3-t1 | 7050 · 88.5 s, touches 0, visited 62, edges_left 0, 3 runs | 7050 · 125.1 s, touches 0, visited 57, edges_left 0, 3 runs | fail: 1.41x the time |
| room2-outside | 7054 · 170.2 s, touches 0, visited 137, edges_left 0, 3 runs | 7054 · 271.2 s, touches 0, visited 119, edges_left 0, 3 runs | fail: 1.59x the time |
| room2-walled | 7050 · 12.8 s, touches 0, visited 1, edges_left 0, 3 runs | 7050 · 9.0 s, touches 0, visited 1, edges_left 0, 3 runs | pass |
| room2-wander-s0 | 0 · 60.1 s, touches 0, visited 68, edges_left 4, 3 runs | 0 · 60.0 s, touches 0, visited 63, edges_left 5, 3 runs | fail: visited 63 < 68 |
| room2-explore-s0 | 0 · 119.6 s, touches 0, visited 113, edges_left 0, 3 runs | 0 · 120.7 s, touches 0, visited 95, edges_left 0, 3 runs | pass |
| room2-wander-s1 | 0 · 60.1 s, touches 0, visited 77, edges_left 3, 3 runs | 0 · 60.2 s, touches 0, visited 57, edges_left 4, 3 runs | fail: visited 57 < 77 |
| room2-explore-s1 | 0 · 81.0 s, touches 0, visited 73, edges_left 0, 3 runs | 0 · 97.7 s, touches 0, visited 87, edges_left 0, 3 runs | fail: 1.21x the time |
