import Foundation
import MusicRenameCore

/// Every sentence the app shows.
enum L {
    static let appName = "Music Rename"

    enum Start {
        static let title = "洋楽のカタカナ表記を、英語に直します"
        static let example = [("クイーン", "Queen"), ("ボヘミアン・ラプソディ", "Bohemian Rhapsody")]
        static let titles = "曲名とアルバム名も直す"
        static let scan = "直す曲を探す"
        static let privacy = "外部に送る情報"
        static let privacyBody = """
            アーティスト名と、一部のアルバム名・曲名だけを送ります。

            送り先：Apple の iTunes 検索、MusicBrainz（音楽データベース）
            """
    }

    enum Scan {
        static let title = "直す曲を探しています"
        static let stop = "中止"
        static let note = "中止しても、次は続きから始められます。"
        static let estimating = "残り時間を計算中"

        static func phase(_ p: StepProgress.Phase?) -> String {
            switch p {
            case .artists: "アーティスト名"
            case .titles: "曲名とアルバム名"
            case .writing: "書き換え"
            case .reading, nil: "曲を読み込んでいます"
            }
        }

        static func remaining(_ seconds: TimeInterval) -> String {
            let minutes = Int((seconds / 60).rounded(.up))
            if minutes <= 1 { return "残り約1分" }
            return minutes < 60 ? "残り約\(minutes)分" : "残り約\(minutes / 60)時間\(minutes % 60)分"
        }
    }

    enum Review {
        static let search = "名前で検索"
        static let checkAll = "すべて選ぶ"
        static let uncheckAll = "すべて外す"
        static let include = "直す"
        static let original = "今の表記"
        static let proposed = "直したあと"
        static let tracks = "曲数"
        static let reason = "理由"
        static let placeholder = "英語名を入力"
        static let open = "Apple Music のページを開く"
        static let back = "戻る"
        static let nothing = "直すものはありませんでした"
        static let noRows = "ありません"
        static let noMatch = "見つかりませんでした"

        static func group(_ g: RowGroup) -> String {
            switch g {
            case .ready: "直す"
            case .check: "要確認"
            case .japanese: "そのまま"
            }
        }

        static func reason(_ code: String) -> String {
            switch code {
            case "weak_match": "別人かもしれない"
            case "maybe_japanese": "日本人かもしれない"
            case "no_candidate": "英語名が不明"
            case "lookup_failed": "通信に失敗"
            case "jp_text": "日本語の名前"
            case "jp_database": "日本で活動"
            case "jp_genre": "邦楽ジャンル"
            case "excluded": "設定で除外"
            default: "要確認"
            }
        }

        static func kind(_ k: Row.Kind) -> String {
            switch k {
            case .artist: "アーティスト"
            case .song: "曲名"
            case .album: "アルバム"
            }
        }

        static func section(_ k: Row.Kind, _ n: Int) -> String { "\(kind(k)) \(n)" }

        static func apply(_ n: Int) -> String { "\(n)件を直す" }
        /// The same number as the button: one row can cover many tracks.
        static func confirmTitle(_ n: Int) -> String { "\(n)件を直しますか？" }
        static let confirmBody = "「履歴」からいつでも元に戻せます。"
        static let confirm = "直す"
        static let cancel = "キャンセル"
        static let nothingToChange = "変更される曲はありません"
        static let nothingToChangeBody = "ミュージックの内容が変わっています。もう一度探してください。"
        static let ok = "OK"
    }

    enum Writing {
        static let title = "書き換えています"
        static let note = "ミュージックを閉じないでください。"
        static let quitTitle = "書き換えの途中です"
        static let quitBody = "一部の曲だけが直った状態になります。「履歴」から元に戻せます。"
        static let quit = "終了する"
        static let stay = "続ける"
    }

    enum Finished {
        static func title(_ r: RunResult, undone: Bool) -> String {
            if r.tracks == 0 { return undone ? "元に戻せませんでした" : "直せませんでした" }
            return undone ? "元に戻しました" : "直しました"
        }
        static let body = "iPhone への反映には、時間がかかることがあります。"
        static func kept(_ n: Int) -> String { "\(n)曲は、あとで変更されていたため戻していません。" }
        static func failed(_ n: Int) -> String { "\(n)件は書き換えられませんでした" }
        static func failure(_ code: String) -> String {
            code == "conflict" ? "途中で内容が変わった" : "書き換えに失敗"
        }
        static let undo = "元に戻す"
        static let done = "完了"
    }

    enum History {
        static let title = "履歴"
        static let close = "閉じる"
        static let empty = "まだ履歴はありません"
        static let undo = "元に戻す"
        static let undoRecord = "元に戻した記録"
        static let loading = "読み込んでいます"
        static func tracks(_ n: Int) -> String { "\(n)曲" }
        static func confirm(_ n: Int) -> String { "\(n)曲を元の表記に戻しますか？" }
    }

    enum Trouble {
        static let retry = "もう一度試す"
        static let back = "戻る"
        static let copy = "詳細をコピー"
        static let copied = "コピーしました"
        static let openMusic = "ミュージックを開いて続ける"
        static let openSettings = "システム設定を開く"

        static func title(_ p: Problem) -> String {
            switch p {
            case .musicNotRunning: "ミュージックが開いていません"
            case .permissionDenied: "ミュージックの操作が許可されていません"
            case .offline: "インターネットにつながっていません"
            case .cancelled, .failed: "うまくいきませんでした"
            }
        }

        static func body(_ p: Problem) -> String {
            switch p {
            case .musicNotRunning: "開いてから続けてください。"
            case .permissionDenied:
                "システム設定の「オートメーション」で、\n\(appName) の「ミュージック」をオンにしてください。"
            case .offline: "接続を確認してください。次は続きから始められます。"
            case .cancelled, .failed:
                "直らないときは、詳細を作者に知らせてください。\n曲やアーティストの名前が含まれることがあります。"
            }
        }
    }
}
