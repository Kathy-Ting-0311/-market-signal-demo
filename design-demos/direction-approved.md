# Direction approved

- 任務：為 Tavreniq 現有專案預覽三個新資料視覺元件（Model leaderboard / Quantile 預測區間 / 特徵重要性）。
- 豁免三方向門的理由：**同一專案內已選定方向後嘅延伸迭代**。Tavreniq 已有已上線嘅 design system（`src/styles.css` 的 CSS tokens、panel/table/segmented/tag 樣式），本預覽係喺既定方向下新增元件，唔屬全新視覺設計。
- 做法：照 `src/styles.css` 的 `--page/--ink/--action/--water-green/--water-rose` 等 tokens 出一份單檔案 HTML 高保真預覽，互動（排序、選列、切換模型/symbol、hover tooltip）用原生 JS。
- 數據：全部為展示用樣本數據，頁面內已標示「非真實回測」。
