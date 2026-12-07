# 台股 IPO 抽籤追蹤器

這是 GitHub Pages 靜態網站，搭配 GitHub Actions 嘗試定期整理公開申購日程與可取得行情。

## 啟用 GitHub Pages
1. 進入 Repository 的 **Settings → Pages**。
2. 在 **Build and deployment → Source** 選擇 **GitHub Actions**。
3. 到 **Actions** 分頁，允許 workflow 執行；手動執行 **Update IPO data and deploy site**。
4. Workflow 成功後，網站網址預期為 https://dream203120-wq.github.io/taiwan-ipo-tracker/

## 自動更新與資料限制
排程設定為每 4 小時嘗試更新一次。資料擷取程式使用的證交所端點及欄位仍須由首次 Actions 執行結果驗證；若官方介面改版或回傳欄位不同，更新工作可能失敗。未經成功執行驗證前，不應視為已經有即時或完整資料。
本版優先處理公開申購日程與可取得行情；財務、歷年股利、董監／外資籌碼等欄位尚未整合。沒有資料時保留空白，不以推測值補齊。
價差與溢價率僅供參考，未扣除申購手續費、交易稅及券商費用，不構成投資建議。

## iPhone 加入主畫面
網站部署成功後，使用 iPhone Safari 開啟網站，點分享按鈕，選「加入主畫面」。本專案含基本 PWA manifest 與 Service Worker；iOS 的圖示呈現及離線行為仍應以實機測試為準。
