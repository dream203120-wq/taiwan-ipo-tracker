# 台股 IPO 抽籤追蹤器

這是 GitHub Pages 靜態網站，搭配 GitHub Actions 嘗試定期整理公開申購日程與可取得行情。

## 啟用 GitHub Pages
1. 進入 Repository 的 **Settings → Pages**。
2. 在 **Build and deployment → Source** 選擇 **GitHub Actions**。
3. 到 **Actions** 分頁，允許 workflow 執行；手動執行 **Update IPO data and deploy site**。
4. Workflow 成功後，網站網址預期為 https://dream203120-wq.github.io/taiwan-ipo-tracker/

## 自動更新與資料限制
排程設定為每 4 小時嘗試更新一次。資料擷取程式使用的證交所端點及欄位仍須由首次 Actions 執行結果驗證；若官方介面改版或回傳欄位不同，更新工作可能失敗。未經成功執行驗證前，不應視為已經有即時或完整資料。
本版整合 TWSE／TPEx OpenAPI 公司基本資料、當期股利與籌碼資料；歷年 EPS 以公開資訊觀測站個股 t164sb04 第 4 季年度累計欄位回補；歷年股利以 FinMind TaiwanStockDividend 補充，合計現金盈餘分配、現金公積分配、股票盈餘配股與股票公積配股，只保存年度摘要，不保存原始資料。FinMind 免費方案限制只適用於股利補充查詢。每輪歷史回補最多送出 250 次請求，超出部分會在後續排程續抓。FinMind Free 方案限個人／非商業使用，須標示資料來源，且不得散布原始資料或建立鏡像服務；本網站只用於個人非商業參考。若已在 GitHub Repository Secrets 設定 FINMIND_TOKEN，更新工作流程會自動帶入；不設定時仍會以未登入請求嘗試，但受免費請求額度限制。<br>
主要經營業務欄位取自公開資訊觀測站（MOPS）「公司基本資料」頁面之公司申報內容，並在個股資料中標示來源；此欄為公司申報的業務說明，不代表產品營收占比或經第三方查證的業務分析。未取得官方欄位時顯示待取得。董監、外資或其他持股欄位僅在取得足夠基礎資料時顯示，其他持股為差額估算，不是官方分類。
價差與溢價率僅供參考，未扣除申購手續費、交易稅及券商費用，不構成投資建議。

## iPhone 加入主畫面
網站部署成功後，使用 iPhone Safari 開啟網站，點分享按鈕，選「加入主畫面」。本專案含基本 PWA manifest 與 Service Worker；iOS 的圖示呈現及離線行為仍應以實機測試為準。
