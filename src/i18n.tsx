import { createContext, useContext, useLayoutEffect, useState, type ReactNode } from 'react';

export type Locale = 'en' | 'zh-HK';
export type MarketColors = 'green-up' | 'red-up';
type Slots = Record<string, string | number>;

const zh: Record<string, string> = {
  'Allocation updated. Review any resulting order draft.': '配置已更新。請檢視由此產生的訂單草稿。',
  'Activating…': '正在啟用…',
  'Raise cash to meet the minimum reserve.': '增持現金以達到最低儲備要求。',
  'Portfolio research': '投資組合研究', 'Historical allocation performance': '配置歷史表現', 'Historical drawdown': '歷史回撤',
  'Historical assumptions': '歷史數據假設', 'Trade timing backtest': '交易時機回測',
  'Equity ceiling': '股票敞口上限', 'Aligned returns': '對齊回報樣本數',
  'The lower of financial capacity and risk tolerance sets your allocation limits.': '配置限制取決於承受損失能力和風險承受意願兩者中較低的一項。',
  'Draft expired. Generate a new preview.': '草稿已過期。請建立新的預覽。',
  'This draft was superseded. Generate a new preview.': '此草稿已被取代。請建立新的預覽。',
  'A fresh execution quote is required.': '需要最新交易報價。',
  'A fresh USD/HKD rate is required before approving this order.': '批核此訂單前需要最新美元兌港元匯率。',
  'Dashboard': '總覽', 'Stock Explorer': '股票搜尋', 'Allocation report': '配置報告', 'Orders': '訂單', 'Settings': '設定',
  'Review rebalancing plan': '檢視再平衡計劃', 'Review order': '檢視訂單', 'View market alert': '查看市場提示',
  'Review updated plan': '檢視更新後的計劃', 'View order': '查看訂單', 'View trade details': '查看成交詳情',
  'View order status': '查看訂單狀態', 'Notifications': '通知', 'Notifications ({count} unread)': '通知（{count} 則未讀）',
  'Unread': '未讀', 'Mark as read': '標為已讀', 'You’re all caught up.': '暫無通知。', 'Loading notifications…': '正在載入通知…',
  'Live delivery connected': '即時通知已連線', 'Connecting to notifications…': '正在連接通知服務…',
  'Reconnecting · checking periodically': '正在重新連線 · 定時檢查更新', 'New notification': '新通知', 'New notifications': '新通知',
  'This resource is no longer available.': '此項資料目前無法查看。', 'Close': '關閉', 'Back to dashboard': '返回總覽',
  'Risk limit breached': '超出風險限制', 'The portfolio is currently outside an allocation limit.': '投資組合目前超出配置限制。',
  'A draft is available for review.': '可檢視訂單草稿。', 'There is no actionable draft at the moment.': '目前沒有可用的訂單草稿。',
  'Cash floor shortfall · {amount}': '現金低於下限 · 尚欠 {amount}',
  'Equity exposure above limit · {amount}': '股票敞口超出上限 · {amount}',
  '{symbol} position above limit · {amount}': '{symbol} 持倉超出上限 · {amount}',
  'Volatility budget exceeded by {amount}': '超出波幅預算 {amount}',
  'Order draft ready': '訂單草稿可供檢視', '{side} {quantity} shares of {symbol}': '{side} {symbol} {quantity} 股',
  'Estimated remaining limits after a full fill': '假設全數成交後預計仍未達標的限制',
  'Draft no longer available': '草稿已不可用', 'Draft expired.': '草稿已過期。',
  'The allocation changed.': '投資配置已變更。', 'A new draft replaced this one.': '此草稿已被新草稿取代。',
  'The plan conditions changed.': '計劃條件已變更。', 'Market Shock Mode paused this draft.': '市場震盪模式已暫停此草稿。',
  'Someone already approved this draft.': '此草稿已獲批核。',
  'A newer preview is available.': '已有更新的預覽。',
  'Open the current plan to check for a replacement.': '開啟目前計劃以查看是否有替代預覽。',
  'Market Shock Mode started': '市場震盪模式啟動', 'Market Shock Mode ended': '市場震盪模式結束',
  '{symbol} moved {move} versus the previous regular close.': '{symbol} 較上一個常規交易時段收市變動 {move}。',
  'Market observation · {feed} · {time}': '市場觀察 · {feed} · {time}',
  'This affects a portfolio holding.': '這影響投資組合內的持倉。',
  'This affects a symbol on your watchlist.': '這影響自選清單上的股票。',
  'Unsubmitted drafts for this symbol are paused. Submitted orders continue through broker reconciliation.':
    '此股票尚未提交的草稿已暫停。已提交的訂單會繼續由券商核對。',
  'The pause for this symbol has been lifted. Review the current plan for any new draft.': '此股票的暫停已解除。請查看目前計劃是否有新草稿。',
  'The regular market session closed.': '常規交易時段已收市。', 'The move returned within the recovery band.': '價格變動已回到恢復範圍。',
  'The symbol is no longer held or watched.': '此股票已不在持倉或自選清單中。',
  'Order partially filled': '訂單部分成交', 'Order fully filled': '訂單全數成交', 'Order rejected': '訂單遭拒',
  'Order needs reconciliation': '訂單有待核對', '{symbol}: {filled} filled, {remaining} remaining.': '{symbol}：已成交 {filled} 股，尚餘 {remaining} 股。',
  '{symbol}: {filled} shares filled at an average of {price}.': '{symbol}：已成交 {filled} 股，平均成交價為 {price}。',
  'Latest reconciled position: {quantity} shares.': '最新已核對持倉：{quantity} 股。',
  'Check the current status before taking any other action on {symbol}.': '對 {symbol} 作進一步操作前，請先確認訂單狀態。',
  'Broker details': '券商資料', 'Simulation': '本機模擬', 'Paper': '模擬交易', 'Live': '實盤',
  'Local simulation · Paper': '本機模擬 · 模擬交易', 'Alpaca Paper': 'Alpaca 模擬交易', 'Alpaca Live': 'Alpaca 實盤',
  'Buy': '買入', 'Sell': '賣出', 'Wait': '等待', 'Filled': '已成交', 'Open': '待成交',
  'Pending submission': '等待提交', 'Partially filled': '部分成交', 'Canceled': '已取消', 'Rejected': '已拒絕',
  'Pending reconciliation': '待核對', 'Limit order preview': '限價單預覽', 'Approve & Submit': '批准並提交',
  'Submitting…': '正在提交…', 'This draft expired. Review the updated plan.': '此草稿已過期。請檢視更新後的計劃。',
  'Submission opens during the next regular U.S. session. Refresh the preview for a current quote.':
    '下個美股常規交易時段才可提交。請更新預覽以取得最新報價。',
  'Why this draft exists': '草稿原因', 'Reduce exposure or restore the cash floor.': '降低敞口或恢復最低現金水平。',
  'Exit sellable whole shares of a zero-target holding.': '賣出目標持倉為零的可售整股。',
  'Use available cash for an underweight holding.': '用可用現金補足低於目標比重的持倉。',
  'Adjust a holding outside its tolerance band.': '調整超出容許範圍的持倉。',
  'Warning': '注意', 'Current constraints': '目前未達標的限制', 'If fully filled · estimate': '假設全數成交 · 估算',
  'Current cash shortfall': '目前現金缺口', 'Estimated gross proceeds': '預計賣出所得總額',
  'Remaining cash shortfall after a full fill': '假設全數成交後的現金缺口',
  'This leg does not clear every limit. Recheck after the fill.': '此筆交易未能處理所有限制。成交後請重新檢查。',
  'Further purchases depend on confirmed sale proceeds and updated buying power.': '後續買入須等待賣出成交確認及購買力更新。',
  'Limit price': '限價', 'Estimated buy amount': '預計買入金額', 'Quantity': '數量', 'Time in force': '有效期', 'Day': '即日有效',
  'Brokerage account': '券商帳戶', 'Brokerage reference': '券商報價', 'Quote time': '報價時間', 'Preview expiry': '預覽到期',
  'Estimated post-trade allocation': '預計成交後配置', 'estimate': '估算', 'Stale rate': '匯率已過時',
  'Trade completed': '交易已完成', 'Side': '方向', 'Filled quantity': '成交數量', 'Average execution price': '平均成交價',
  'Total executed amount': '成交總額', 'Fees': '費用', 'Completed': '成交時間', 'Updated position': '更新後的持倉',
  'Refreshing position': '正在更新持倉', 'Order reference': '訂單編號', '{quantity} shares': '{quantity} 股',
  '{count} more completed trades waiting.': '尚有 {count} 筆已完成交易待查看。', 'View order details': '查看訂單詳情',
  'Order details': '訂單詳情', 'Order history': '訂單紀錄', 'Status': '狀態', 'Average price': '平均價',
  'Language': '語言', 'Gain/loss colors': '升跌顏色', 'Green up / Red down': '升綠跌紅', 'Red up / Green down': '升紅跌綠',
  'Edit risk profile': '編輯風險設定', 'Risk assessment': '風險評估', 'Risk questionnaire': '風險問卷',
  'Risk category': '風險類別', 'Financial capacity': '承受損失能力', 'Financial capacity for loss': '承受損失能力',
  'Risk tolerance': '風險承受意願', 'Trading experience': '交易經驗', 'Equity cap': '股票敞口上限',
  'Cash floor': '最低現金比重', 'Volatility budget': '波幅預算', 'Individual-stock limit': '個別股票上限',
  'per stock': '每隻股票', 'Conservative': '保守型', 'Balanced': '平衡型', 'Growth': '增長型', 'Experienced': '資深',
  'Intermediate': '中級', 'Foundational': '基礎', 'Unassessed': '未評估', 'Risk questionnaire required': '須完成風險問卷',
  '{level} experience': '交易經驗：{level}', 'Review the rules that govern your allocation.': '查看適用於你的配置規則。',
  'Continue to dashboard': '前往總覽', 'View allocation report': '查看配置報告', 'Review risk profile': '查看風險設定',
  'Set an optional goal': '設定投資目標（選填）', 'Portfolio goal saved.': '投資目標已儲存。', 'Investor profile': '投資者設定',
  'Loading your workspace…': '正在載入工作區…', 'Loading risk assessment…': '正在載入風險評估…',
  'Portfolio workspace': '投資組合工作區', 'Portfolio value': '投資組合價值', 'Brokerage balance': '券商帳戶結餘',
  '{cash} in cash': '現金 {cash}', 'Daily P&L': '每日損益', 'Execution mode': '交易模式', 'Replay session': '歷史重播',
  'Historical session': '歷史交易時段', 'Synthetic prices · REPLAY': '模擬價格 · 歷史重播',
  'Portfolio and market activity': '投資組合與市場動態', 'Brokerage connection': '券商連線', 'Retry': '重試',
  'Display currency': '顯示貨幣', 'HKD valuation unavailable · USD values shown': '暫無港元估值 · 顯示美元數值',
  'Valuation estimate': '估算匯率', 'HKD per USD': '港元兌一美元', 'Stale': '已過時',
  'Allocation': '配置', 'Target allocation': '目標配置', 'Portfolio composition': '投資組合構成',
  'Current': '目前', 'Target': '目標', 'Asset': '資產', 'Post-trade': '成交後',
  'After open orders': '未完成訂單成交後', 'Drift to target': '與目標差距', 'Band': '容許範圍', 'Target USD': '目標金額（USD）',
  'Compare a custom allocation': '比較自訂配置', 'Allocation constraints': '配置限制', 'Current versus target': '目前與目標配置',
  'Risk and return': '風險與回報', 'Efficient frontier': '有效前沿', 'Rebalancing review': '再平衡檢視',
  'Review and approve each order individually': '逐筆檢視及批核訂單', 'Refresh plan': '更新計劃',
  'Market Shock Mode': '市場震盪模式', 'Hard limit breach': '超出硬性限制', 'Ready for review': '可供檢視',
  'Waiting for signal': '等待訊號', 'Within range': '在容許範圍內', 'Waiting for FX': '等待匯率',
  'Outstanding order': '有待完成的訂單', 'Review blocked': '暫不可檢視',
  'Wait for fresh FX data before reviewing the cash requirement.': '請等待最新匯率，再檢視現金要求。',
  'The current draft is ready to review.': '目前草稿可供檢視。',
  'The draft is available for review while waiting for a signal.': '等待訊號期間仍可檢視草稿。',
  'Current allocation is within its tolerance bands.': '目前配置在容許範圍內。',
  'Wait for the broker to confirm the outstanding order.': '請等待券商確認未完成的訂單。',
  'The current positions or quote do not support a draft.': '目前的持倉或報價未能支持建立草稿。',
  'A current draft is unavailable during Market Shock Mode.': '市場震盪模式期間暫無可用草稿。',
  'Required USD cash': '所需美元現金', 'Latest plan': '最新計劃', 'Order preview unavailable': '未有可用訂單預覽',
  'Market Overview': '市場概覽', 'Market overview': '市場概覽', 'U.S. market sessions · Hong Kong time': '美股交易時段 · 香港時間',
  'Market': '市場', 'Replay': '重播', 'Loading': '載入中', 'Market closed': '市場已收市', 'Market open': '市場開市',
  'Delayed': '延遲', 'Unavailable': '暫無資料', 'Reconnecting': '正在重新連線', 'Feed unavailable': '行情連線未能使用',
  'Live · {feed}': '即時 · {feed}', 'IEX exchange coverage': '僅涵蓋 IEX 交易所', 'Last trade': '最近成交',
  'Last bar': '最近 K 線', 'Candles': 'K 線來源', 'Awaiting data': '等待資料', 'Prior close': '上日收市價',
  'No candles available': '未有 K 線資料', 'Loading market data…': '正在載入行情…', 'Session change': '時段變動',
  'Next regular open': '下次常規開市', 'Current session': '目前交易時段', 'Last completed session': '上一個已完成交易時段',
  'Trading signals': '交易訊號', 'Refresh signals': '更新訊號', 'Refreshing…': '更新中…',
  'Signal': '訊號', 'Forecast': '預測', 'Threshold': '門檻', 'Generated': '產生時間',
  'Waiting for daily data': '等待每日資料', 'Stale data': '資料已過時', 'Insufficient data': '資料不足',
  'Positions': '持倉', 'Cash balance': '現金結餘', 'Shares': '股數', 'Fills': '成交紀錄',
  'Portfolio goal': '投資目標', 'Set a goal': '設定目標', 'Edit goal': '編輯目標', 'Save goal': '儲存目標', 'Cancel': '取消',
  'Saving…': '儲存中…', 'Target amount': '目標金額', 'Currency': '貨幣', 'Target date': '目標日期',
  'Amount remaining': '尚欠金額', 'Surplus': '超出目標金額', 'Progress': '進度', 'Cumulative investment P&L': '累計投資損益',
  'Current portfolio equity': '目前投資組合淨值', 'Current portfolio equity unavailable': '暫無投資組合淨值',
  'Daily returns calendar': '每日回報日曆', 'NYSE session dates · USD P&L': '紐約交易日期 · 美元損益',
  'Previous month': '上個月', 'Next month': '下個月', 'Closed': '收市', 'Missing': '缺資料', 'Pending': '等待中',
  'Gain': '盈利', 'Loss': '虧損', 'Zero': '零損益', 'Darker shades mean larger USD P&L.': '顏色越深表示美元損益幅度越大。',
  'Loading session history…': '正在載入交易時段紀錄…', 'Session close': '收市時間',
  'Beginning equity': '期初淨值', 'Ending equity': '期末淨值', 'Net external cash flows': '外部資金淨流入',
  'USD return': '美元回報', 'HKD return': '港元回報', 'No NYSE trading session.': '當天沒有紐約交易時段。',
  'This session has not closed.': '此交易時段尚未收市。', 'Closing equity or cash-flow records are missing.': '缺少收市淨值或現金流紀錄。',
  'Return percentages are unavailable because the cash-flow time is missing.': '缺少現金流時間，未能計算回報百分比。',
  'Sun': '日', 'Mon': '一', 'Tue': '二', 'Wed': '三', 'Thu': '四', 'Fri': '五', 'Sat': '六',
  'Load Replay example': '載入重播範例', 'Continue': '繼續', 'Back': '上一步', 'Calculate allocation': '計算配置',
  'Estimating allocation…': '正在計算配置…', 'Question {step} of {total}': '第 {step} 題，共 {total} 題',
  'Go to Stock Explorer': '前往股票搜尋', 'Symbol or company': '股票代號或公司', 'Search': '搜尋',
  'Search U.S. stocks and ETFs.': '搜尋美國股票及 ETF。', 'Add to watchlist': '加入自選', 'Remove from watchlist': '移出自選',
  'Analyze in portfolio': '在配置中分析', 'Portfolio allocation analysis': '投資組合配置分析', 'Hypothetical': '假設情境',
  'Use this allocation': '採用此配置', 'Calculate analysis': '計算分析', 'Analysis mode': '分析模式',
  'Compare a custom weight': '比較自訂比重', 'Optimize with my picks': '用自選資產優化', 'Fixed asset': '固定比重資產',
  'Weight (%)': '比重（%）', 'Active target': '目前目標', 'Custom analysis': '自訂分析', 'Analysis candidates': '分析候選資產',
  'Check the latest order status.': '查看最新訂單狀態。',
  'Load older notifications': '載入較早通知', 'Local paper account': '本機模擬帳戶',
  'This risk episode has ended. The amounts below were recorded during the breach.': '此風險事件已結束。下列金額為超限當時的紀錄。',
  'Active': '進行中', 'Ended': '已結束', 'Withdrawal': '提取資金', 'Last verified rate': '上次確認的匯率',
  'Outstanding quantities': '未成交數量', '{quantity} shares remaining': '尚餘 {quantity} 股',
  'Replay execution uses the final 30 seconds of the historical session.': '歷史重播使用該交易時段最後 30 秒模擬執行。',
  'Set risk profile': '設定風險資料', 'Skip to content': '跳至內容', 'Workspace': '工作區',
  'Portfolio summary': '投資組合摘要', 'Loading portfolio…': '正在載入投資組合…', 'Loading market configuration…': '正在載入市場設定…',
  'Brokerage data unavailable.': '暫無券商資料。', 'Session return adjusts for external cash activity.': '交易時段回報已調整外部資金流動。',
  'Cash activity or the valuation period is unavailable.': '暫無現金流動或估值時段資料。', 'Net external flow': '外部資金淨流入',
  'Watching for a confirmed fill': '等待確認成交', 'Loading analysis candidates…': '正在載入分析候選資產…',
  'Chart source': '圖表來源', 'Chart range': '圖表時段', 'Watchlist': '自選清單', 'fallback': '備用來源',
  'Last available session': '最近有資料的交易時段', 'Session': '交易時段',
  'Currency estimate': '估算匯率', 'Brokerage data': '券商資料', 'Loading questionnaire…': '正在載入問卷…',
  'What is your main investment goal?': '你的主要投資目標是甚麼？', 'Preserve capital': '保本', 'Generate income': '賺取收益', 'Grow capital': '資本增值',
  'When will you need most of this money?': '你預計何時需要使用這筆資金的大部分？', 'Within 2 years': '兩年內', '2–5 years': '兩至五年', 'More than 5 years': '五年以上',
  'How much will you withdraw in the next 12 months?': '未來 12 個月會提取多少資金？', 'Withdrawal currency': '提取貨幣',
  'How much is available to invest (USD)?': '可投資金額（USD）是多少？',
  'How many months of essential expenses are in emergency savings?': '應急儲蓄可支付多少個月的基本開支？',
  'Under 3 months': '不足三個月', '3–6 months': '三至六個月', 'Over 6 months': '六個月以上',
  'Could an investment loss affect essential expenses?': '投資虧損會否影響基本開支？', 'Yes': '會', 'No': '不會',
  'What temporary decline could you tolerate?': '你可承受多少短期跌幅？', 'Up to 5%': '最高 5%', 'Up to 15%': '最高 15%', 'Up to 30%': '最高 30%',
  'If USD 10,000 fell to USD 8,500, what would you do?': '若 USD 10,000 跌至 USD 8,500，你會怎樣做？',
  'Sell most of it': '賣出大部分持倉', 'Hold': '繼續持有', 'Consider buying more': '考慮增持',
  'How long have you managed investments?': '你有多少年投資經驗？', 'Never': '從未', 'Under 3 years': '不足三年', '3 years or more': '三年或以上',
  'How often did you trade in the last 12 months?': '過去 12 個月交易過多少次？', '1–5 times': '一至五次', '6 or more times': '六次或以上',
  'What is the most advanced product you have traded?': '你曾交易過哪類較複雜的產品？', 'None': '沒有',
  'ETFs or mutual funds': 'ETF 或互惠基金', 'Individual stocks': '個別股票', 'Options or other derivatives': '期權或其他衍生工具',
  'Which statement describes your experience with limit orders?': '以下哪句描述你的限價單經驗？',
  'I have never used one. It may go unfilled if the limit cannot be met.': '我從未使用。若未達限價，訂單可能不會成交。',
  'I have placed one. It may go unfilled if the limit cannot be met.': '我曾使用。若未達限價，訂單可能不會成交。',
  'It always executes at the specified price, even if the market never reaches it.': '即使市場未達指定價格，訂單仍一定會成交。',
  'Choose an answer.': '請選擇答案。', 'Enter a valid USD amount (investable funds must be positive).': '請輸入有效的美元金額。可投資金額須大於零。',
  'Planned withdrawals exceed investable funds. Check both amounts.': '計劃提取金額超過可投資資金，請檢查兩個金額。',
  'Your trading answers show prior experience. Review your investing history and products.': '答案顯示你曾交易，請檢查投資經驗及產品。',
  'You reported trades in the past year. Select a product you traded.': '你表示過往一年曾交易，請選擇曾交易的產品。',
  'A horizon under two years limits financial capacity to Conservative.': '投資期不足兩年，損失承受能力屬保守型。',
  'A two- to five-year horizon limits financial capacity to Balanced.': '投資期為兩至五年，損失承受能力最高屬平衡型。',
  'Emergency savings below three months limit financial capacity to Conservative.': '應急儲蓄不足三個月，損失承受能力屬保守型。',
  'Three to six months of emergency savings limits financial capacity to Balanced.': '應急儲蓄為三至六個月，損失承受能力最高屬平衡型。',
  'Losses could affect essential expenses.': '損失可能影響基本開支。',
  'Withdrawals of at least 35% limit financial capacity to Conservative.': '計劃提取至少 35% 資金，損失承受能力屬保守型。',
  'Planned withdrawals reserve at least {weight} in cash.': '計劃提取資金，須預留至少 {weight} 現金。',
  'Your horizon, savings and essential-expense answers support Growth capacity.': '你的投資期、儲蓄及基本開支答案支持增長型配置。',
  'ETFs and USD are eligible. A limit buy can execute only at or below its limit, and a limit sell only at or above it. Either can remain unfilled.':
    '可配置 ETF 及美元。限價買入只可按限價或更低價格成交，限價賣出只可按限價或更高價格成交，兩者均可能不成交。',
  'ETFs and USD are eligible. Review the target gap, available cash or shares, and the limit price before approving.':
    '可配置 ETF 及美元。批准前請檢查與目標的差距、可用現金或股票及限價。',
  'Individual U.S. stocks are eligible for custom allocation analysis under a 5% per-stock ceiling.':
    '自訂配置可包含個別美股，每隻上限為 5%。',
  'Capital preservation / income / growth goal': '保本／收益／增值目標', 'Acceptable temporary drawdown': '可承受短期回撤',
  'Response to a 15% decline': '面對 15% 跌幅的反應', 'Review the highlighted answers.': '請檢查已標示的答案。',
  'Orders are only available during regular U.S. hours.': '只可在美股常規交易時段下單。',
  'The quote moved outside this limit. Generate a new preview.': '報價已超出限價，請建立新預覽。',
  'This draft expired or was superseded. Generate a new preview.': '此草稿已過期或被取代，請建立新預覽。',
  'Market Shock Mode paused this preview. Review the current plan.': '市場震盪模式已暫停此預覽。請查看目前計劃。',
  'The whole-share adjustment changed. Generate a new preview.': '整股調整數量已變更，請建立新預覽。',
  'Enter a positive goal amount, USD or HKD, and a target date.': '請輸入正數目標金額，選擇 USD 或 HKD，以及目標日期。',
  'Orders can only be submitted during a regular U.S. session.': '只可在美股常規交易時段提交訂單。',
  'Allocated': '已配置', 'Unknown': '未知', 'Cash fallback': '全現金備用配置', 'Buying power': '購買力',
  'Checking allocation…': '正在檢查配置…', 'Review rebalance': '檢視再平衡', 'Start risk questionnaire': '開始風險問卷',
  'Choose a supported currency.': '請選擇支援的貨幣。',
};

export function translate(locale: Locale, text: string, slots: Slots = {}) {
  return (locale === 'zh-HK' ? zh[text] ?? text : text).replace(/\{(\w+)\}/g, (_, key: string) => String(slots[key] ?? ''));
}

const read = (key: string) => { try { return localStorage.getItem(key); } catch { return null; } };
function initialLocale(): Locale {
  const saved = read('tavreniq.locale');
  if (saved === 'en' || saved === 'zh-HK') return saved;
  for (const lang of navigator.languages.length ? navigator.languages : [navigator.language]) {
    if (/^zh(?:$|-(?:hk|tw|mo|hant)(?:-|$))/i.test(lang)) return 'zh-HK';
    if (/^en(?:-|$)/i.test(lang)) return 'en';
  }
  return 'en';
}
let formatLocale: Locale = 'en';
export const currentLocale = () => formatLocale;
export const number = (value: number, options?: Intl.NumberFormatOptions) => new Intl.NumberFormat(formatLocale, options).format(value);
export const inCurrency = (value: number, code: 'USD' | 'HKD') =>
  number(value, { style: 'currency', currency: code, currencyDisplay: 'code' });
const Preferences = createContext({
  locale: 'en' as Locale, marketColors: 'green-up' as MarketColors,
  setLocale: (_locale: Locale) => {}, setMarketColors: (_colors: MarketColors) => {},
});
export const usePreferences = () => useContext(Preferences);
export const useText = () => {
  const { locale } = usePreferences();
  return (text: string, slots?: Slots) => translate(locale, text, slots);
};

export function PreferencesProvider({ children }: { children: ReactNode }) {
  const [locale, setLocale] = useState(initialLocale);
  const [marketColors, setMarketColors] = useState<MarketColors>(() => read('tavreniq.market-colors') === 'red-up' ? 'red-up' : 'green-up');
  formatLocale = locale;
  useLayoutEffect(() => {
    document.documentElement.lang = locale;
    document.documentElement.dataset.marketColors = marketColors;
    try { localStorage.setItem('tavreniq.locale', locale); localStorage.setItem('tavreniq.market-colors', marketColors); } catch { /* Session only. */ }
  }, [locale, marketColors]);
  return <Preferences.Provider value={{ locale, marketColors, setLocale, setMarketColors }}>{children}</Preferences.Provider>;
}
