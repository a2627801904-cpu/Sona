using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Effects;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;

namespace SonaInstaller
{
    public static class Theme
    {
        public static SolidColorBrush Brush(byte r, byte g, byte b, byte a)
        {
            var br = new SolidColorBrush(Color.FromArgb(a, r, g, b));
            br.Freeze();
            return br;
        }

        public static SolidColorBrush Brush(byte r, byte g, byte b)
        {
            return Brush(r, g, b, 255);
        }

        public static readonly SolidColorBrush BgWindow = Brush(20, 20, 22);
        public static readonly SolidColorBrush BgCard = Brush(28, 28, 30);
        public static readonly SolidColorBrush BgCardAlt = Brush(36, 36, 40);
        public static readonly SolidColorBrush BgInput = Brush(14, 14, 16);
        public static readonly SolidColorBrush BorderSubtle = Brush(255, 255, 255, 26);
        public static readonly SolidColorBrush BorderRim = Brush(255, 255, 255, 42);
        public static readonly SolidColorBrush FgPrimary = Brush(245, 245, 247);
        public static readonly SolidColorBrush FgSecondary = Brush(235, 235, 245, 178);
        public static readonly SolidColorBrush FgMuted = Brush(235, 235, 245, 112);
        public static readonly SolidColorBrush Accent = Brush(10, 132, 255);
        public static readonly SolidColorBrush AccentHover = Brush(40, 148, 255);
        public static readonly SolidColorBrush AccentSoft = Brush(10, 132, 255, 38);
        public static readonly SolidColorBrush Ok = Brush(48, 209, 88);
        public static readonly SolidColorBrush OkSoft = Brush(48, 209, 88, 36);
        public static readonly SolidColorBrush Warn = Brush(255, 159, 10);
        public static readonly SolidColorBrush WarnSoft = Brush(255, 159, 10, 36);
        public static readonly SolidColorBrush Err = Brush(255, 69, 58);
        public static readonly SolidColorBrush ErrSoft = Brush(255, 69, 58, 38);
        public static readonly FontFamily UiFont = new FontFamily("Segoe UI Variable Text, Microsoft YaHei UI, Segoe UI");
        public static readonly FontFamily MonoFont = new FontFamily("Cascadia Mono, Consolas, Courier New");
    }

    public class AssetStatus
    {
        public string Name;
        public string Detail;
        public bool Ready;
        public string RelativePath;
        public string DownloadUrl;
    }

    public class InstallerWindow : Window
    {
        private const string SourceZipUrl = "https://github.com/a2627801904-cpu/Sona/archive/refs/heads/main.zip";

        private readonly string _sourceDir;
        private readonly string _installDir;
        private readonly bool _selfTestMode;
        private readonly bool _autoInstallMode;
        private readonly bool _isStandalone;
        private readonly bool _forceSkipDownload;
        private readonly bool _forceNoShortcut;

        private Grid _pageHost;
        private List<UIElement> _pages = new List<UIElement>();
        private List<Border> _stepTabs = new List<Border>();
        private List<TextBlock> _stepTabTexts = new List<TextBlock>();
        private int _currentPage = 0;

        // Page 1 (Welcome)
        private TextBlock _welcomeEnvBadge;

        // Page 2 (Options & Pre-flight)
        private TextBox _dirBox;
        private StackPanel _checkListPanel;
        private TextBlock _preflightSummary;
        private CheckBox _chkVenv;
        private CheckBox _chkDownload;

        // Page 3 (Desktop Shortcut tab)
        private TextBox _shortcutNameBox;
        private TextBlock _shortcutPreviewLabel;
        private TextBlock _shortcutPathPreview;
        private TextBlock _shortcutFeedback;
        private CheckBox _chkDesktopShortcut;
        private CheckBox _chkStartMenuShortcut;
        private Button _createShortcutNowBtn;

        // Page 4 (Progress)
        private TextBlock _progHeadline;
        private TextBlock _progSubline;
        private Border _progFill;
        private Border _progTrack;
        private List<Ellipse> _stepDots = new List<Ellipse>();
        private List<TextBlock> _stepLabels = new List<TextBlock>();
        private List<TextBlock> _stepStates = new List<TextBlock>();
        private TextBox _logBox;
        private Border _logContainer;
        private Button _logToggleBtn;
        private Button _cancelInstallBtn;

        // Page 4 (Finish)
        private Border _doneBadgeBorder;
        private TextBlock _doneBadgeText;
        private TextBlock _doneTitle;
        private TextBlock _doneSubtitle;
        private StackPanel _doneDetailPanel;
        private CheckBox _chkLaunchNow;
        private Button _donePrimaryBtn;
        private Button _doneSecondaryBtn;
        private Button _doneRetryBtn;

        private Process _runningProc;
        private bool _isInstalling;
        private int _lastExitCode = -1;

        public InstallerWindow(
            string sourceDir,
            string targetDir,
            bool selfTest,
            bool autoInstall,
            bool forceSkipDownload,
            bool forceNoShortcut)
        {
            _sourceDir = sourceDir;
            _installDir = targetDir;
            _selfTestMode = selfTest;
            _autoInstallMode = autoInstall;
            _isStandalone = !IsLocalSourceReady(sourceDir);
            _forceSkipDownload = forceSkipDownload;
            _forceNoShortcut = forceNoShortcut;

            Title = "声映 Sona 安装向导";
            Width = 740;
            Height = 540;
            WindowStartupLocation = WindowStartupLocation.CenterScreen;
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            ResizeMode = ResizeMode.NoResize;
            FontFamily = Theme.UiFont;
            Foreground = Theme.FgPrimary;
            TextOptions.SetTextFormattingMode(this, TextFormattingMode.Ideal);
            TextOptions.SetTextRenderingMode(this, TextRenderingMode.Grayscale);

            TryLoadWindowIcon();
            Content = BuildRootChrome();

            if (_forceSkipDownload && _chkDownload != null)
            {
                _chkDownload.IsChecked = false;
            }
            if (_forceNoShortcut)
            {
                if (_chkDesktopShortcut != null) _chkDesktopShortcut.IsChecked = false;
                if (_chkStartMenuShortcut != null) _chkStartMenuShortcut.IsChecked = false;
            }

            RefreshPreflight();
            ShowPage(0);

            if (_selfTestMode)
            {
                Loaded += OnSelfTestLoaded;
            }
            else if (_autoInstallMode)
            {
                Loaded += OnAutoInstallLoaded;
            }
        }

        private static bool IsLocalSourceReady(string dir)
        {
            return File.Exists(System.IO.Path.Combine(dir, "install.ps1"))
                && File.Exists(System.IO.Path.Combine(dir, "app", "main.py"));
        }

        private void TryLoadWindowIcon()
        {
            try
            {
                string ico = System.IO.Path.Combine(_sourceDir, "assets", "app_icon.ico");
                if (File.Exists(ico))
                {
                    Icon = BitmapFrame.Create(new Uri(ico, UriKind.Absolute));
                    return;
                }
                string exePath = Process.GetCurrentProcess().MainModule.FileName;
                using (var sysIcon = System.Drawing.Icon.ExtractAssociatedIcon(exePath))
                {
                    if (sysIcon != null)
                    {
                        Icon = System.Windows.Interop.Imaging.CreateBitmapSourceFromHIcon(
                            sysIcon.Handle,
                            Int32Rect.Empty,
                            BitmapSizeOptions.FromEmptyOptions());
                    }
                }
            }
            catch { }
        }

        private UIElement BuildRootChrome()
        {
            var outer = new Grid { Margin = new Thickness(14) };

            var shadowLayer = new Border
            {
                Background = Theme.BgWindow,
                CornerRadius = new CornerRadius(18),
                Effect = new DropShadowEffect
                {
                    BlurRadius = 24,
                    ShadowDepth = 6,
                    Opacity = 0.55,
                    Color = Colors.Black
                }
            };

            var frame = new Border
            {
                Background = Theme.BgWindow,
                BorderBrush = Theme.BorderRim,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(18)
            };

            var rootGrid = new Grid();
            rootGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(48) });
            rootGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });

            // Top custom titlebar (draggable)
            var titleBar = new Grid { Background = Brushes.Transparent };
            titleBar.MouseLeftButtonDown += delegate (object s, MouseButtonEventArgs e)
            {
                if (e.ChangedButton == MouseButton.Left)
                {
                    try { DragMove(); } catch { }
                }
            };

            var titleLeft = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(20, 0, 0, 0)
            };
            titleLeft.Children.Add(BuildMiniLogo(20));
            titleLeft.Children.Add(new TextBlock
            {
                Text = "声映",
                FontSize = 13.5,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgPrimary,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(8, 0, 5, 0)
            });
            titleLeft.Children.Add(new TextBlock
            {
                Text = "Sona 安装向导",
                FontSize = 12.5,
                Foreground = Theme.FgMuted,
                VerticalAlignment = VerticalAlignment.Center
            });
            titleBar.Children.Add(titleLeft);

            // Labeled step tabs in top-center (欢迎 · 环境 · 快捷方式 · 安装 · 完成)
            var stepRow = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };
            string[] tabTitles = new string[] { "欢迎", "环境", "快捷方式", "安装", "完成" };
            for (int i = 0; i < tabTitles.Length; i++)
            {
                int pageIdx = i;
                var txt = new TextBlock
                {
                    Text = tabTitles[i],
                    FontSize = 11.5,
                    FontWeight = i == 0 ? FontWeights.SemiBold : FontWeights.Normal,
                    Foreground = i == 0 ? Brushes.White : Theme.FgMuted,
                    VerticalAlignment = VerticalAlignment.Center
                };
                var tab = new Border
                {
                    CornerRadius = new CornerRadius(11),
                    Padding = new Thickness(10, 4, 10, 4),
                    Background = i == 0 ? Theme.Accent : Brushes.Transparent,
                    Margin = new Thickness(2, 0, 2, 0),
                    Cursor = (i <= 2) ? Cursors.Hand : Cursors.Arrow,
                    Child = txt
                };
                if (i <= 2)
                {
                    tab.MouseLeftButtonUp += delegate
                    {
                        if (!_isInstalling)
                        {
                            if (pageIdx == 1) RefreshPreflight();
                            if (pageIdx == 2) UpdateShortcutPreview();
                            ShowPage(pageIdx);
                        }
                    };
                }
                _stepTabs.Add(tab);
                _stepTabTexts.Add(txt);
                stepRow.Children.Add(tab);
            }
            titleBar.Children.Add(stepRow);

            // Window controls top-right
            var winControls = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 12, 0)
            };
            var minBtn = MakeChromeIconButton("—", "最小化");
            minBtn.Click += delegate { WindowState = WindowState.Minimized; };
            var closeBtn = MakeChromeIconButton("×", "关闭");
            closeBtn.Click += delegate { HandleCloseRequest(); };
            winControls.Children.Add(minBtn);
            winControls.Children.Add(closeBtn);
            titleBar.Children.Add(winControls);

            var titleBorder = new Border
            {
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(0, 0, 0, 1),
                Child = titleBar
            };
            Grid.SetRow(titleBorder, 0);
            rootGrid.Children.Add(titleBorder);

            // Pages container
            _pageHost = new Grid { Margin = new Thickness(28, 22, 28, 24) };
            _pages.Add(BuildWelcomePage());
            _pages.Add(BuildOptionsPage());
            _pages.Add(BuildShortcutPage());
            _pages.Add(BuildProgressPage());
            _pages.Add(BuildFinishPage());
            foreach (var p in _pages)
            {
                p.Visibility = Visibility.Collapsed;
                _pageHost.Children.Add(p);
            }
            Grid.SetRow(_pageHost, 1);
            rootGrid.Children.Add(_pageHost);

            frame.Child = rootGrid;
            outer.Children.Add(shadowLayer);
            outer.Children.Add(frame);
            return outer;
        }

        private UIElement BuildMiniLogo(double size)
        {
            var box = new Viewbox { Width = size, Height = size };
            var canvas = new Canvas { Width = 24, Height = 24 };

            var bg = new Rectangle
            {
                Width = 24, Height = 24, RadiusX = 6, RadiusY = 6,
                Fill = new LinearGradientBrush(Color.FromRgb(29, 32, 42), Color.FromRgb(10, 11, 15), 90),
                Stroke = Theme.BorderRim,
                StrokeThickness = 0.7
            };
            canvas.Children.Add(bg);

            AddRoundedRect(canvas, 6.2, 5.2, 2.4, 5.6, 1.2, Color.FromRgb(10, 132, 255));
            AddRoundedRect(canvas, 10.8, 3.2, 2.4, 9.6, 1.2, Color.FromRgb(90, 200, 250));
            AddRoundedRect(canvas, 15.4, 5.2, 2.4, 5.6, 1.2, Color.FromRgb(10, 132, 255));
            AddRoundedRect(canvas, 6.8, 15.0, 10.4, 1.9, 0.95, Color.FromArgb(190, 235, 235, 245));
            AddRoundedRect(canvas, 4.4, 18.4, 15.2, 2.4, 1.2, Color.FromRgb(245, 245, 247));

            box.Child = canvas;
            return box;
        }

        private static void AddRoundedRect(Canvas c, double x, double y, double w, double h, double r, Color color)
        {
            var rect = new Rectangle
            {
                Width = w, Height = h, RadiusX = r, RadiusY = r,
                Fill = new SolidColorBrush(color)
            };
            Canvas.SetLeft(rect, x);
            Canvas.SetTop(rect, y);
            c.Children.Add(rect);
        }

        // ============================================================ Page 1: Welcome
        private UIElement BuildWelcomePage()
        {
            var grid = new Grid();
            grid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            var center = new StackPanel
            {
                VerticalAlignment = VerticalAlignment.Center,
                HorizontalAlignment = HorizontalAlignment.Center,
                Width = 620
            };

            var heroIcon = new Border
            {
                HorizontalAlignment = HorizontalAlignment.Center,
                Margin = new Thickness(0, 0, 0, 18),
                Effect = new DropShadowEffect
                {
                    BlurRadius = 24,
                    ShadowDepth = 6,
                    Opacity = 0.55,
                    Color = Color.FromRgb(10, 132, 255)
                },
                Child = BuildMiniLogo(78)
            };
            center.Children.Add(heroIcon);

            center.Children.Add(new TextBlock
            {
                Text = "欢迎使用 声映 Sona",
                FontSize = 27,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgPrimary,
                HorizontalAlignment = HorizontalAlignment.Center
            });

            center.Children.Add(new TextBlock
            {
                Text = "声起字映 · 100% 本地离线的实时双语字幕工具",
                FontSize = 14,
                Foreground = Theme.FgSecondary,
                HorizontalAlignment = HorizontalAlignment.Center,
                Margin = new Thickness(0, 8, 0, 22)
            });

            // 3 feature highlight cards
            var cards = new Grid { Margin = new Thickness(0, 0, 0, 18) };
            cards.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            cards.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(12) });
            cards.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            cards.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(12) });
            cards.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            var c1 = MakeFeatureCard("~300 ms 边说边译", "本地显卡直推，说话瞬间出草稿，无需云端 API。");
            var c2 = MakeFeatureCard("日 / 英 / 混说三档", "日语对话、英语精听与多语混说一键切换。");
            var c3 = MakeFeatureCard("桌面浮窗 + 手机副屏", "无边框透明叠加，手机扫码即可同步观看。");
            Grid.SetColumn(c1, 0);
            Grid.SetColumn(c2, 2);
            Grid.SetColumn(c3, 4);
            cards.Children.Add(c1);
            cards.Children.Add(c2);
            cards.Children.Add(c3);
            center.Children.Add(cards);

            var badgeBorder = new Border
            {
                Background = Theme.BgCard,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(14),
                Padding = new Thickness(16, 6, 16, 6),
                HorizontalAlignment = HorizontalAlignment.Center
            };
            _welcomeEnvBadge = new TextBlock
            {
                Text = "正在检测运行环境…",
                FontSize = 12,
                Foreground = Theme.FgSecondary
            };
            badgeBorder.Child = _welcomeEnvBadge;
            center.Children.Add(badgeBorder);

            Grid.SetRow(center, 0);
            grid.Children.Add(center);

            // Bottom bar
            var footer = new Grid { Margin = new Thickness(0, 12, 0, 0) };
            footer.Children.Add(new TextBlock
            {
                Text = "开源免费 · 所有语音与翻译均在本机完成",
                FontSize = 12,
                Foreground = Theme.FgMuted,
                VerticalAlignment = VerticalAlignment.Center
            });
            var nextBtn = MakePrimaryButton("开始安装 →");
            nextBtn.HorizontalAlignment = HorizontalAlignment.Right;
            nextBtn.Click += delegate
            {
                RefreshPreflight();
                ShowPage(1);
            };
            footer.Children.Add(nextBtn);
            Grid.SetRow(footer, 1);
            grid.Children.Add(footer);

            return grid;
        }

        private Border MakeFeatureCard(string title, string desc)
        {
            var stack = new StackPanel();
            stack.Children.Add(new TextBlock
            {
                Text = title,
                FontSize = 13.5,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgPrimary,
                Margin = new Thickness(0, 0, 0, 5)
            });
            stack.Children.Add(new TextBlock
            {
                Text = desc,
                FontSize = 12,
                Foreground = Theme.FgMuted,
                TextWrapping = TextWrapping.Wrap,
                LineHeight = 18
            });
            return new Border
            {
                Background = Theme.BgCard,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(14),
                Padding = new Thickness(14, 13, 14, 13),
                Child = stack
            };
        }

        // ============================================================ Page 2: Options
        private UIElement BuildOptionsPage()
        {
            var grid = new Grid();
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            var header = new StackPanel { Margin = new Thickness(0, 0, 0, 14) };
            header.Children.Add(new TextBlock
            {
                Text = "安装位置与环境体检",
                FontSize = 20,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgPrimary
            });
            _preflightSummary = new TextBlock
            {
                Text = "确认目录与安装项后点击「立即安装」，已有配置与模型不会重复下载。",
                FontSize = 12.5,
                Foreground = Theme.FgSecondary,
                Margin = new Thickness(0, 4, 0, 0)
            };
            header.Children.Add(_preflightSummary);
            Grid.SetRow(header, 0);
            grid.Children.Add(header);

            var body = new StackPanel();

            // Target directory card
            var dirCard = new Border
            {
                Background = Theme.BgCard,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(13),
                Padding = new Thickness(14, 11, 14, 11),
                Margin = new Thickness(0, 0, 0, 12)
            };
            var dirGrid = new Grid();
            dirGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(76) });
            dirGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            dirGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var dirLabel = new TextBlock
            {
                Text = "安装目录",
                FontSize = 12.5,
                Foreground = Theme.FgSecondary,
                VerticalAlignment = VerticalAlignment.Center
            };
            _dirBox = new TextBox
            {
                Text = _installDir,
                Background = Brushes.Transparent,
                Foreground = Theme.FgPrimary,
                BorderThickness = new Thickness(0),
                Padding = new Thickness(10, 6, 10, 6),
                FontSize = 12.5,
                FontFamily = Theme.MonoFont,
                IsReadOnly = false,
                VerticalContentAlignment = VerticalAlignment.Center
            };
            _dirBox.LostFocus += delegate { RefreshPreflight(); };
            var dirInputWrap = new Border
            {
                Background = Theme.BgInput,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(9),
                Child = _dirBox
            };
            var browseBtn = MakeSecondaryButton("更改…");
            browseBtn.Margin = new Thickness(8, 0, 0, 0);
            browseBtn.Click += delegate
            {
                using (var dlg = new System.Windows.Forms.FolderBrowserDialog())
                {
                    dlg.Description = "选择 声映 Sona 项目目录";
                    dlg.SelectedPath = _dirBox.Text;
                    if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK)
                    {
                        _dirBox.Text = dlg.SelectedPath;
                        RefreshPreflight();
                    }
                }
            };
            Grid.SetColumn(dirLabel, 0);
            Grid.SetColumn(dirInputWrap, 1);
            Grid.SetColumn(browseBtn, 2);
            dirGrid.Children.Add(dirLabel);
            dirGrid.Children.Add(dirInputWrap);
            dirGrid.Children.Add(browseBtn);
            dirCard.Child = dirGrid;
            body.Children.Add(dirCard);

            // Two-column layout: Left = Asset preflight card, Right = Install options card
            var split = new Grid();
            split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.25, GridUnitType.Star) });
            split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(12) });
            split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.0, GridUnitType.Star) });

            var leftCard = new Border
            {
                Background = Theme.BgCard,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(13),
                Padding = new Thickness(14, 12, 14, 12)
            };
            var leftStack = new StackPanel();
            leftStack.Children.Add(new TextBlock
            {
                Text = "当前资产检测",
                FontSize = 12,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgMuted,
                Margin = new Thickness(0, 0, 0, 8)
            });
            _checkListPanel = new StackPanel();
            leftStack.Children.Add(_checkListPanel);
            leftCard.Child = leftStack;
            Grid.SetColumn(leftCard, 0);
            split.Children.Add(leftCard);

            var rightCard = new Border
            {
                Background = Theme.BgCard,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(13),
                Padding = new Thickness(14, 12, 14, 12)
            };
            var optStack = new StackPanel();
            optStack.Children.Add(new TextBlock
            {
                Text = "安装选项",
                FontSize = 12,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgMuted,
                Margin = new Thickness(0, 0, 0, 10)
            });
            _chkVenv = MakeOptionCheck("配置 Python 虚拟环境并安装依赖", true);
            _chkDownload = MakeOptionCheck("自动补齐缺失的模型与引擎", true);
            optStack.Children.Add(_chkVenv);
            optStack.Children.Add(_chkDownload);

            optStack.Children.Add(new TextBlock
            {
                Text = "提示：已有 config.yaml 与本地模型会自动保留，不重复下载。下一步可自定义桌面快捷方式。",
                FontSize = 11.5,
                Foreground = Theme.FgMuted,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 14, 0, 0),
                LineHeight = 17
            });
            rightCard.Child = optStack;
            Grid.SetColumn(rightCard, 2);
            split.Children.Add(rightCard);

            body.Children.Add(split);
            Grid.SetRow(body, 1);
            grid.Children.Add(body);

            // Footer
            var footer = new Grid { Margin = new Thickness(0, 16, 0, 0) };
            var backBtn = MakeSecondaryButton("← 上一步");
            backBtn.HorizontalAlignment = HorizontalAlignment.Left;
            backBtn.Click += delegate { ShowPage(0); };
            var nextShortcutBtn = MakePrimaryButton("下一步：快捷方式 →");
            nextShortcutBtn.HorizontalAlignment = HorizontalAlignment.Right;
            nextShortcutBtn.Click += delegate
            {
                UpdateShortcutPreview();
                ShowPage(2);
            };
            footer.Children.Add(backBtn);
            footer.Children.Add(nextShortcutBtn);
            Grid.SetRow(footer, 2);
            grid.Children.Add(footer);

            return grid;
        }

        // ============================================================ Page 3: Desktop Shortcut Tab
        private UIElement BuildShortcutPage()
        {
            var grid = new Grid();
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            var header = new StackPanel { Margin = new Thickness(0, 0, 0, 14) };
            header.Children.Add(new TextBlock
            {
                Text = "桌面快捷方式",
                FontSize = 20,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgPrimary
            });
            header.Children.Add(new TextBlock
            {
                Text = "设置桌面与开始菜单快捷入口，启动时自动静默运行、不弹出黑色控制台窗口。",
                FontSize = 12.5,
                Foreground = Theme.FgSecondary,
                Margin = new Thickness(0, 4, 0, 0)
            });
            Grid.SetRow(header, 0);
            grid.Children.Add(header);

            var split = new Grid();
            split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(0.95, GridUnitType.Star) });
            split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(14) });
            split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.35, GridUnitType.Star) });

            // Left: live desktop icon preview card
            var previewCard = new Border
            {
                Background = Theme.BgCard,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(14),
                Padding = new Thickness(18, 22, 18, 18)
            };
            var previewStack = new StackPanel
            {
                VerticalAlignment = VerticalAlignment.Center,
                HorizontalAlignment = HorizontalAlignment.Center
            };
            previewStack.Children.Add(new TextBlock
            {
                Text = "桌面图标预览",
                FontSize = 11.5,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgMuted,
                HorizontalAlignment = HorizontalAlignment.Center,
                Margin = new Thickness(0, 0, 0, 18)
            });
            var iconStage = new Border
            {
                Background = Theme.BgInput,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(16),
                Padding = new Thickness(26, 20, 26, 16),
                HorizontalAlignment = HorizontalAlignment.Center
            };
            var iconInner = new StackPanel { HorizontalAlignment = HorizontalAlignment.Center };
            iconInner.Children.Add(BuildMiniLogo(64));
            _shortcutPreviewLabel = new TextBlock
            {
                Text = "声映 Sona",
                FontSize = 13,
                FontWeight = FontWeights.Medium,
                Foreground = Theme.FgPrimary,
                HorizontalAlignment = HorizontalAlignment.Center,
                Margin = new Thickness(0, 10, 0, 0)
            };
            iconInner.Children.Add(_shortcutPreviewLabel);
            iconStage.Child = iconInner;
            previewStack.Children.Add(iconStage);

            _shortcutPathPreview = new TextBlock
            {
                Text = "目标：桌面\\声映 Sona.lnk",
                FontSize = 11.5,
                FontFamily = Theme.MonoFont,
                Foreground = Theme.FgMuted,
                HorizontalAlignment = HorizontalAlignment.Center,
                TextWrapping = TextWrapping.Wrap,
                TextAlignment = TextAlignment.Center,
                Margin = new Thickness(0, 14, 0, 0)
            };
            previewStack.Children.Add(_shortcutPathPreview);
            previewCard.Child = previewStack;
            Grid.SetColumn(previewCard, 0);
            split.Children.Add(previewCard);

            // Right: shortcut settings card
            var optCard = new Border
            {
                Background = Theme.BgCard,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(14),
                Padding = new Thickness(16, 14, 16, 14)
            };
            var optStack = new StackPanel();
            optStack.Children.Add(new TextBlock
            {
                Text = "快捷方式设置",
                FontSize = 12,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgMuted,
                Margin = new Thickness(0, 0, 0, 12)
            });

            _chkDesktopShortcut = MakeOptionCheck("创建桌面快捷方式（推荐）", true);
            _chkStartMenuShortcut = MakeOptionCheck("同时添加到 Windows 开始菜单", false);
            _chkDesktopShortcut.Checked += delegate { UpdateShortcutPreview(); };
            _chkDesktopShortcut.Unchecked += delegate { UpdateShortcutPreview(); };
            _chkStartMenuShortcut.Checked += delegate { UpdateShortcutPreview(); };
            _chkStartMenuShortcut.Unchecked += delegate { UpdateShortcutPreview(); };
            optStack.Children.Add(_chkDesktopShortcut);
            optStack.Children.Add(_chkStartMenuShortcut);

            optStack.Children.Add(new TextBlock
            {
                Text = "快捷方式名称",
                FontSize = 12,
                Foreground = Theme.FgSecondary,
                Margin = new Thickness(0, 6, 0, 6)
            });
            _shortcutNameBox = new TextBox
            {
                Text = "声映 Sona",
                Background = Brushes.Transparent,
                Foreground = Theme.FgPrimary,
                BorderThickness = new Thickness(0),
                Padding = new Thickness(10, 7, 10, 7),
                FontSize = 13,
                VerticalContentAlignment = VerticalAlignment.Center
            };
            _shortcutNameBox.TextChanged += delegate { UpdateShortcutPreview(); };
            var nameWrap = new Border
            {
                Background = Theme.BgInput,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(9),
                Margin = new Thickness(0, 0, 0, 14),
                Child = _shortcutNameBox
            };
            optStack.Children.Add(nameWrap);

            var quickRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            _createShortcutNowBtn = MakeSecondaryButton("立即生成快捷方式");
            _createShortcutNowBtn.Click += delegate { CreateShortcutsStandalone(); };
            quickRow.Children.Add(_createShortcutNowBtn);
            optStack.Children.Add(quickRow);

            _shortcutFeedback = new TextBlock
            {
                Text = "已安装过环境时，可直接点上方按钮立即创建或更新快捷方式。",
                FontSize = 11.5,
                Foreground = Theme.FgMuted,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 10, 0, 0),
                LineHeight = 17
            };
            optStack.Children.Add(_shortcutFeedback);

            optCard.Child = optStack;
            Grid.SetColumn(optCard, 2);
            split.Children.Add(optCard);

            Grid.SetRow(split, 1);
            grid.Children.Add(split);

            // Footer
            var footer = new Grid { Margin = new Thickness(0, 16, 0, 0) };
            var backBtn = MakeSecondaryButton("← 上一步");
            backBtn.HorizontalAlignment = HorizontalAlignment.Left;
            backBtn.Click += delegate { ShowPage(1); };
            var installBtn = MakePrimaryButton("立即安装");
            installBtn.HorizontalAlignment = HorizontalAlignment.Right;
            installBtn.Click += delegate { StartInstallation(); };
            footer.Children.Add(backBtn);
            footer.Children.Add(installBtn);
            Grid.SetRow(footer, 2);
            grid.Children.Add(footer);

            return grid;
        }

        private string GetCleanShortcutName()
        {
            string raw = (_shortcutNameBox != null) ? _shortcutNameBox.Text.Trim() : "声映 Sona";
            if (string.IsNullOrWhiteSpace(raw)) raw = "声映 Sona";
            foreach (char bad in System.IO.Path.GetInvalidFileNameChars())
            {
                raw = raw.Replace(bad.ToString(), "");
            }
            if (raw.EndsWith(".lnk", StringComparison.OrdinalIgnoreCase))
            {
                raw = raw.Substring(0, raw.Length - 4).Trim();
            }
            return string.IsNullOrWhiteSpace(raw) ? "声映 Sona" : raw;
        }

        private void UpdateShortcutPreview()
        {
            if (_shortcutPreviewLabel == null || _shortcutPathPreview == null) return;
            string name = GetCleanShortcutName();
            _shortcutPreviewLabel.Text = name;
            bool desk = _chkDesktopShortcut != null && _chkDesktopShortcut.IsChecked == true;
            bool menu = _chkStartMenuShortcut != null && _chkStartMenuShortcut.IsChecked == true;
            if (desk && menu)
                _shortcutPathPreview.Text = string.Format("目标：桌面 与 开始菜单\\{0}.lnk", name);
            else if (desk)
                _shortcutPathPreview.Text = string.Format("目标：桌面\\{0}.lnk", name);
            else if (menu)
                _shortcutPathPreview.Text = string.Format("目标：开始菜单\\{0}.lnk", name);
            else
                _shortcutPathPreview.Text = "未勾选任何快捷方式（将跳过创建）";
        }

        private async void CreateShortcutsStandalone()
        {
            bool desk = _chkDesktopShortcut.IsChecked == true;
            bool menu = _chkStartMenuShortcut.IsChecked == true;
            if (!desk && !menu)
            {
                _shortcutFeedback.Foreground = Theme.Warn;
                _shortcutFeedback.Text = "请先勾选至少一个快捷方式位置（桌面或开始菜单）。";
                return;
            }
            string root = _dirBox.Text.Trim();
            string name = GetCleanShortcutName();
            _createShortcutNowBtn.IsEnabled = false;
            _shortcutFeedback.Foreground = Theme.FgSecondary;
            _shortcutFeedback.Text = "正在生成快捷方式…";

            string result = await Task.Run(delegate
            {
                return RunCreateShortcutScript(root, name, desk, menu);
            });

            _createShortcutNowBtn.IsEnabled = true;
            if (result.StartsWith("OK:"))
            {
                _shortcutFeedback.Foreground = Theme.Ok;
                _shortcutFeedback.Text = "✓ " + result.Substring(3);
            }
            else
            {
                _shortcutFeedback.Foreground = Theme.Warn;
                _shortcutFeedback.Text = result;
            }
        }

        private string RunCreateShortcutScript(string root, string shortcutName, bool desktop, bool startMenu)
        {
            if (!desktop && !startMenu) return "SKIP";
            string pyExe = System.IO.Path.Combine(root, ".venv", "Scripts", "python.exe");
            string scScript = System.IO.Path.Combine(root, "scripts", "create_shortcut.py");
            if (!File.Exists(pyExe))
            {
                return "尚未创建 .venv 虚拟环境，请先点击右下角「立即安装」。";
            }
            if (!File.Exists(scScript))
            {
                return "未找到 scripts\\create_shortcut.py。";
            }
            var args = new List<string>();
            args.Add("\"" + scScript + "\"");
            args.Add("--name");
            args.Add("\"" + shortcutName + ".lnk\"");
            if (!desktop) args.Add("--no-desktop");
            if (startMenu) args.Add("--start-menu");
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = pyExe,
                    Arguments = string.Join(" ", args.ToArray()),
                    WorkingDirectory = root,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                using (var proc = Process.Start(psi))
                {
                    if (proc == null) return "无法启动快捷方式生成脚本。";
                    string stdout = proc.StandardOutput.ReadToEnd();
                    string stderr = proc.StandardError.ReadToEnd();
                    proc.WaitForExit(10000);
                    if (proc.ExitCode == 0)
                    {
                        string where = (desktop && startMenu) ? "桌面与开始菜单" : (desktop ? "桌面" : "开始菜单");
                        return string.Format("OK:已创建「{0}」快捷方式到{1}", shortcutName, where);
                    }
                    return "创建失败：" + (string.IsNullOrWhiteSpace(stderr) ? stdout : stderr).Trim();
                }
            }
            catch (Exception ex)
            {
                return "创建异常：" + ex.Message;
            }
        }

        private CheckBox MakeOptionCheck(string text, bool isChecked)
        {
            var chk = new CheckBox
            {
                Content = new TextBlock
                {
                    Text = text,
                    Foreground = Theme.FgPrimary,
                    FontSize = 12.5,
                    TextWrapping = TextWrapping.Wrap,
                    VerticalAlignment = VerticalAlignment.Center
                },
                IsChecked = isChecked,
                Margin = new Thickness(0, 0, 0, 12),
                Cursor = Cursors.Hand
            };
            chk.Template = BuildAppleCheckBoxTemplate();
            return chk;
        }

        private static ControlTemplate BuildAppleCheckBoxTemplate()
        {
            var tpl = new ControlTemplate(typeof(CheckBox));
            var gridFactory = new FrameworkElementFactory(typeof(Grid));
            var c1 = new FrameworkElementFactory(typeof(ColumnDefinition));
            c1.SetValue(ColumnDefinition.WidthProperty, new GridLength(24));
            var c2 = new FrameworkElementFactory(typeof(ColumnDefinition));
            c2.SetValue(ColumnDefinition.WidthProperty, new GridLength(1, GridUnitType.Star));
            gridFactory.AppendChild(c1);
            gridFactory.AppendChild(c2);

            var box = new FrameworkElementFactory(typeof(Border), "box");
            box.SetValue(Border.WidthProperty, 17.0);
            box.SetValue(Border.HeightProperty, 17.0);
            box.SetValue(Border.CornerRadiusProperty, new CornerRadius(5));
            box.SetValue(Border.BackgroundProperty, Theme.BgInput);
            box.SetValue(Border.BorderBrushProperty, Theme.BorderRim);
            box.SetValue(Border.BorderThicknessProperty, new Thickness(1));
            box.SetValue(FrameworkElement.HorizontalAlignmentProperty, HorizontalAlignment.Left);
            box.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
            box.SetValue(Grid.ColumnProperty, 0);

            var mark = new FrameworkElementFactory(typeof(TextBlock), "mark");
            mark.SetValue(TextBlock.TextProperty, "✓");
            mark.SetValue(TextBlock.FontSizeProperty, 11.5);
            mark.SetValue(TextBlock.FontWeightProperty, FontWeights.Bold);
            mark.SetValue(TextBlock.ForegroundProperty, Brushes.White);
            mark.SetValue(FrameworkElement.HorizontalAlignmentProperty, HorizontalAlignment.Center);
            mark.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
            mark.SetValue(UIElement.VisibilityProperty, Visibility.Collapsed);
            box.AppendChild(mark);

            var cp = new FrameworkElementFactory(typeof(ContentPresenter));
            cp.SetValue(Grid.ColumnProperty, 1);
            cp.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);

            gridFactory.AppendChild(box);
            gridFactory.AppendChild(cp);
            tpl.VisualTree = gridFactory;

            var checkedTrigger = new Trigger { Property = CheckBox.IsCheckedProperty, Value = true };
            checkedTrigger.Setters.Add(new Setter(Border.BackgroundProperty, Theme.Accent, "box"));
            checkedTrigger.Setters.Add(new Setter(Border.BorderBrushProperty, Theme.Accent, "box"));
            checkedTrigger.Setters.Add(new Setter(UIElement.VisibilityProperty, Visibility.Visible, "mark"));
            tpl.Triggers.Add(checkedTrigger);

            return tpl;
        }

        // ============================================================ Page 3: Progress
        private UIElement BuildProgressPage()
        {
            var grid = new Grid();
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            var head = new StackPanel { Margin = new Thickness(0, 0, 0, 14) };
            _progHeadline = new TextBlock
            {
                Text = "正在配置 声映 Sona…",
                FontSize = 20,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgPrimary
            };
            _progSubline = new TextBlock
            {
                Text = "请稍候，正在准备运行环境与本地模型。",
                FontSize = 12.5,
                Foreground = Theme.FgSecondary,
                Margin = new Thickness(0, 4, 0, 12)
            };
            head.Children.Add(_progHeadline);
            head.Children.Add(_progSubline);

            _progTrack = new Border
            {
                Height = 6,
                CornerRadius = new CornerRadius(3),
                Background = Theme.Brush(255, 255, 255, 24),
                ClipToBounds = true
            };
            _progFill = new Border
            {
                Height = 6,
                Width = 36,
                HorizontalAlignment = HorizontalAlignment.Left,
                CornerRadius = new CornerRadius(3),
                Background = Theme.Accent
            };
            _progTrack.Child = _progFill;
            head.Children.Add(_progTrack);

            Grid.SetRow(head, 0);
            grid.Children.Add(head);

            // Stepper card + collapsible log viewer
            var body = new Grid();
            body.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            body.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            body.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });

            var stepCard = new Border
            {
                Background = Theme.BgCard,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(14),
                Padding = new Thickness(16, 12, 16, 12),
                Margin = new Thickness(0, 0, 0, 10)
            };
            var stepPanel = new StackPanel();
            string[] names = new string[]
            {
                "检测并配置 Python 独立虚拟环境 (.venv)",
                "初始化目录结构与本地配置文件",
                "核验推理引擎与语音 / 翻译模型权重",
                "生成启动入口与桌面快捷方式"
            };
            for (int i = 0; i < names.Length; i++)
            {
                var row = new Grid { Margin = new Thickness(0, 5, 0, 5) };
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(22) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                var dot = new Ellipse
                {
                    Width = 9, Height = 9,
                    Fill = Theme.Brush(255, 255, 255, 45),
                    VerticalAlignment = VerticalAlignment.Center,
                    HorizontalAlignment = HorizontalAlignment.Left
                };
                var lbl = new TextBlock
                {
                    Text = names[i],
                    FontSize = 13,
                    Foreground = Theme.FgSecondary,
                    VerticalAlignment = VerticalAlignment.Center
                };
                var st = new TextBlock
                {
                    Text = "等待中",
                    FontSize = 11.5,
                    Foreground = Theme.FgMuted,
                    VerticalAlignment = VerticalAlignment.Center
                };
                Grid.SetColumn(dot, 0);
                Grid.SetColumn(lbl, 1);
                Grid.SetColumn(st, 2);
                row.Children.Add(dot);
                row.Children.Add(lbl);
                row.Children.Add(st);
                stepPanel.Children.Add(row);

                _stepDots.Add(dot);
                _stepLabels.Add(lbl);
                _stepStates.Add(st);
            }
            stepCard.Child = stepPanel;
            Grid.SetRow(stepCard, 0);
            body.Children.Add(stepCard);

            _logToggleBtn = new Button
            {
                Content = "▸ 查看详细安装日志",
                Background = Brushes.Transparent,
                BorderThickness = new Thickness(0),
                Foreground = Theme.FgSecondary,
                FontSize = 12,
                HorizontalAlignment = HorizontalAlignment.Left,
                Padding = new Thickness(2, 4, 8, 4),
                Cursor = Cursors.Hand
            };
            _logToggleBtn.Click += delegate
            {
                bool show = _logContainer.Visibility != Visibility.Visible;
                _logContainer.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
                _logToggleBtn.Content = show ? "▾ 收起详细安装日志" : "▸ 查看详细安装日志";
            };
            Grid.SetRow(_logToggleBtn, 1);
            body.Children.Add(_logToggleBtn);

            _logBox = new TextBox
            {
                IsReadOnly = true,
                AcceptsReturn = true,
                TextWrapping = TextWrapping.Wrap,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                Background = Theme.BgInput,
                Foreground = Theme.FgSecondary,
                BorderThickness = new Thickness(0),
                FontFamily = Theme.MonoFont,
                FontSize = 11.5,
                Padding = new Thickness(10, 8, 10, 8)
            };
            _logContainer = new Border
            {
                Background = Theme.BgInput,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(10),
                Visibility = Visibility.Collapsed,
                Margin = new Thickness(0, 4, 0, 0),
                Child = _logBox
            };
            Grid.SetRow(_logContainer, 2);
            body.Children.Add(_logContainer);

            Grid.SetRow(body, 1);
            grid.Children.Add(body);

            var footer = new Grid { Margin = new Thickness(0, 12, 0, 0) };
            _cancelInstallBtn = MakeSecondaryButton("取消安装");
            _cancelInstallBtn.HorizontalAlignment = HorizontalAlignment.Right;
            _cancelInstallBtn.Click += delegate { CancelInstallation(); };
            footer.Children.Add(_cancelInstallBtn);
            Grid.SetRow(footer, 2);
            grid.Children.Add(footer);

            return grid;
        }

        // ============================================================ Page 4: Finish
        private UIElement BuildFinishPage()
        {
            var grid = new Grid();
            grid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            var center = new StackPanel
            {
                VerticalAlignment = VerticalAlignment.Center,
                Width = 620
            };

            _doneBadgeBorder = new Border
            {
                Width = 56,
                Height = 56,
                CornerRadius = new CornerRadius(28),
                Background = Theme.OkSoft,
                BorderBrush = Theme.Ok,
                BorderThickness = new Thickness(1.5),
                HorizontalAlignment = HorizontalAlignment.Center,
                Margin = new Thickness(0, 0, 0, 14)
            };
            _doneBadgeText = new TextBlock
            {
                Text = "✓",
                FontSize = 26,
                FontWeight = FontWeights.Bold,
                Foreground = Theme.Ok,
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };
            _doneBadgeBorder.Child = _doneBadgeText;
            center.Children.Add(_doneBadgeBorder);

            _doneTitle = new TextBlock
            {
                Text = "声映 Sona 已准备就绪",
                FontSize = 23,
                FontWeight = FontWeights.SemiBold,
                Foreground = Theme.FgPrimary,
                HorizontalAlignment = HorizontalAlignment.Center
            };
            center.Children.Add(_doneTitle);

            _doneSubtitle = new TextBlock
            {
                Text = "全部环境、引擎与模型权重均已就位，现在即可开始体验。",
                FontSize = 13,
                Foreground = Theme.FgSecondary,
                HorizontalAlignment = HorizontalAlignment.Center,
                TextAlignment = TextAlignment.Center,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 6, 0, 18)
            };
            center.Children.Add(_doneSubtitle);

            var detailCard = new Border
            {
                Background = Theme.BgCard,
                BorderBrush = Theme.BorderSubtle,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(14),
                Padding = new Thickness(16, 13, 16, 13),
                Margin = new Thickness(0, 0, 0, 16)
            };
            _doneDetailPanel = new StackPanel();
            detailCard.Child = _doneDetailPanel;
            center.Children.Add(detailCard);

            _chkLaunchNow = MakeOptionCheck("完成时立即启动 声映 Sona 桌面浮窗", true);
            _chkLaunchNow.HorizontalAlignment = HorizontalAlignment.Center;
            center.Children.Add(_chkLaunchNow);

            Grid.SetRow(center, 0);
            grid.Children.Add(center);

            var footer = new Grid { Margin = new Thickness(0, 10, 0, 0) };
            var leftBtns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Left };
            _doneSecondaryBtn = MakeSecondaryButton("打开项目目录");
            _doneSecondaryBtn.Click += delegate
            {
                try { Process.Start("explorer.exe", _dirBox.Text); } catch { }
            };
            _doneRetryBtn = MakeSecondaryButton("重新检测");
            _doneRetryBtn.Margin = new Thickness(8, 0, 0, 0);
            _doneRetryBtn.Visibility = Visibility.Collapsed;
            _doneRetryBtn.Click += delegate
            {
                RefreshPreflight();
                ShowPage(1);
            };
            leftBtns.Children.Add(_doneSecondaryBtn);
            leftBtns.Children.Add(_doneRetryBtn);

            _donePrimaryBtn = MakePrimaryButton("完成并启动");
            _donePrimaryBtn.HorizontalAlignment = HorizontalAlignment.Right;
            _donePrimaryBtn.Click += delegate { CompleteAndExit(); };

            footer.Children.Add(leftBtns);
            footer.Children.Add(_donePrimaryBtn);
            Grid.SetRow(footer, 1);
            grid.Children.Add(footer);

            return grid;
        }

        // ============================================================ Helpers & Controls
        private Button MakeChromeIconButton(string text, string tooltip)
        {
            var btn = new Button
            {
                Content = text,
                ToolTip = tooltip,
                Width = 28,
                Height = 28,
                Background = Brushes.Transparent,
                Foreground = Theme.FgSecondary,
                BorderThickness = new Thickness(0),
                FontSize = 14,
                Cursor = Cursors.Hand,
                Margin = new Thickness(2, 0, 2, 0)
            };
            btn.Template = BuildRoundedButtonTemplate(new CornerRadius(14), Brushes.Transparent, Theme.Brush(255, 255, 255, 26));
            return btn;
        }

        private Button MakePrimaryButton(string text)
        {
            var btn = new Button
            {
                Content = text,
                Foreground = Brushes.White,
                FontSize = 13,
                FontWeight = FontWeights.SemiBold,
                Padding = new Thickness(22, 9, 22, 9),
                Cursor = Cursors.Hand,
                BorderThickness = new Thickness(0)
            };
            btn.Template = BuildRoundedButtonTemplate(new CornerRadius(10), Theme.Accent, Theme.AccentHover);
            return btn;
        }

        private Button MakeSecondaryButton(string text)
        {
            var btn = new Button
            {
                Content = text,
                Foreground = Theme.FgPrimary,
                FontSize = 12.5,
                FontWeight = FontWeights.Medium,
                Padding = new Thickness(16, 8, 16, 8),
                Cursor = Cursors.Hand,
                BorderThickness = new Thickness(1)
            };
            btn.Template = BuildRoundedButtonTemplate(
                new CornerRadius(10),
                Theme.Brush(255, 255, 255, 16),
                Theme.Brush(255, 255, 255, 30),
                Theme.BorderSubtle);
            return btn;
        }

        private static ControlTemplate BuildRoundedButtonTemplate(
            CornerRadius radius, Brush normalBg, Brush hoverBg, Brush borderBrush = null)
        {
            var tpl = new ControlTemplate(typeof(Button));
            var borderFactory = new FrameworkElementFactory(typeof(Border), "bd");
            borderFactory.SetValue(Border.BackgroundProperty, normalBg);
            borderFactory.SetValue(Border.CornerRadiusProperty, radius);
            borderFactory.SetValue(Border.BorderBrushProperty, borderBrush ?? Brushes.Transparent);
            borderFactory.SetValue(Border.BorderThicknessProperty, borderBrush != null ? new Thickness(1) : new Thickness(0));
            borderFactory.SetValue(Border.PaddingProperty, new TemplateBindingExtension(Button.PaddingProperty));

            var cp = new FrameworkElementFactory(typeof(ContentPresenter));
            cp.SetValue(ContentPresenter.HorizontalAlignmentProperty, HorizontalAlignment.Center);
            cp.SetValue(ContentPresenter.VerticalAlignmentProperty, VerticalAlignment.Center);
            borderFactory.AppendChild(cp);

            tpl.VisualTree = borderFactory;

            var hoverTrigger = new Trigger { Property = UIElement.IsMouseOverProperty, Value = true };
            hoverTrigger.Setters.Add(new Setter(Border.BackgroundProperty, hoverBg, "bd"));
            tpl.Triggers.Add(hoverTrigger);

            var disabledTrigger = new Trigger { Property = UIElement.IsEnabledProperty, Value = false };
            disabledTrigger.Setters.Add(new Setter(UIElement.OpacityProperty, 0.45, "bd"));
            tpl.Triggers.Add(disabledTrigger);

            return tpl;
        }

        private void ShowPage(int index)
        {
            _currentPage = index;
            for (int i = 0; i < _pages.Count; i++)
            {
                _pages[i].Visibility = (i == index) ? Visibility.Visible : Visibility.Collapsed;
                if (i == index)
                {
                    _stepTabs[i].Background = Theme.Accent;
                    _stepTabTexts[i].Foreground = Brushes.White;
                    _stepTabTexts[i].FontWeight = FontWeights.SemiBold;
                }
                else if (i < index)
                {
                    _stepTabs[i].Background = Theme.Brush(255, 255, 255, 16);
                    _stepTabTexts[i].Foreground = Theme.FgSecondary;
                    _stepTabTexts[i].FontWeight = FontWeights.Normal;
                }
                else
                {
                    _stepTabs[i].Background = Brushes.Transparent;
                    _stepTabTexts[i].Foreground = Theme.FgMuted;
                    _stepTabTexts[i].FontWeight = FontWeights.Normal;
                }
            }
            var fade = new DoubleAnimation(0.0, 1.0, TimeSpan.FromMilliseconds(160));
            _pages[index].BeginAnimation(UIElement.OpacityProperty, fade);
        }

        // ============================================================ Pre-flight Check
        private static string NormalizeDir(string p)
        {
            try { return System.IO.Path.GetFullPath(p).TrimEnd('\\', '/'); }
            catch { return (p ?? "").Trim().TrimEnd('\\', '/'); }
        }

        private static bool PathsEqual(string a, string b)
        {
            return string.Equals(NormalizeDir(a), NormalizeDir(b), StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsSubPath(string candidate, string parent)
        {
            string c = NormalizeDir(candidate) + "\\";
            string p = NormalizeDir(parent) + "\\";
            return c.StartsWith(p, StringComparison.OrdinalIgnoreCase) && !string.Equals(c, p, StringComparison.OrdinalIgnoreCase);
        }

        private List<AssetStatus> ScanAssets(string root)
        {
            var list = new List<AssetStatus>();
            bool canCopyFromSource = !_isStandalone && !PathsEqual(root, _sourceDir) && Directory.Exists(_sourceDir);

            bool venvOk = File.Exists(System.IO.Path.Combine(root, ".venv", "Scripts", "python.exe"));
            list.Add(new AssetStatus
            {
                Name = "Python 独立环境 (.venv)",
                Ready = venvOk,
                Detail = venvOk ? "已就绪" : "自动配置",
                RelativePath = ".venv\\"
            });

            bool vadOk = File.Exists(System.IO.Path.Combine(root, "models", "silero_vad.onnx"));
            bool vadSrc = canCopyFromSource && File.Exists(System.IO.Path.Combine(_sourceDir, "models", "silero_vad.onnx"));
            list.Add(new AssetStatus
            {
                Name = "Silero VAD 语音切句",
                Ready = vadOk,
                Detail = vadOk ? "已就位" : (vadSrc ? "将从安装包复制" : "将自动下载 (~2 MB)"),
                RelativePath = "models\\silero_vad.onnx",
                DownloadUrl = "https://github.com/snakers4/silero-vad"
            });

            bool speechOk = File.Exists(System.IO.Path.Combine(root, "vendor", "speech.cpp", "v0.15.0", "speech.exe"));
            bool speechSrc = canCopyFromSource && File.Exists(System.IO.Path.Combine(_sourceDir, "vendor", "speech.cpp", "v0.15.0", "speech.exe"));
            list.Add(new AssetStatus
            {
                Name = "speech.cpp 听写引擎",
                Ready = speechOk,
                Detail = speechOk ? "已就位" : (speechSrc ? "将从安装包复制" : "将自动下载"),
                RelativePath = "vendor\\speech.cpp\\v0.15.0\\speech.exe",
                DownloadUrl = "https://github.com/nyosegawa/speech.cpp/releases/tag/v0.15.0"
            });

            string speechDir = System.IO.Path.Combine(root, "models", "speech.cpp");
            string speechDirSrc = System.IO.Path.Combine(_sourceDir, "models", "speech.cpp");
            bool haasOk = HasFileMatching(speechDir, "*Haas*gguf");
            bool cohereOk = HasFileMatching(speechDir, "*cohere*gguf");
            bool srcModelsOk = canCopyFromSource && HasFileMatching(speechDirSrc, "*Haas*gguf") && HasFileMatching(speechDirSrc, "*cohere*gguf");
            list.Add(new AssetStatus
            {
                Name = "语音识别模型 (日语 / 英语混说)",
                Ready = haasOk && cohereOk,
                Detail = (haasOk && cohereOk) ? "2/2 已就位" : (srcModelsOk ? "将从安装包复制" : string.Format("{0}/2 就位（自动拉取）", (haasOk ? 1 : 0) + (cohereOk ? 1 : 0))),
                RelativePath = "models\\speech.cpp\\",
                DownloadUrl = "https://huggingface.co/sakasegawa"
            });

            bool llamaOk = File.Exists(System.IO.Path.Combine(root, "vendor", "llama.cpp", "b13101", "llama-server.exe"));
            bool llamaSrc = canCopyFromSource && File.Exists(System.IO.Path.Combine(_sourceDir, "vendor", "llama.cpp", "b13101", "llama-server.exe"));
            list.Add(new AssetStatus
            {
                Name = "llama.cpp 翻译引擎",
                Ready = llamaOk,
                Detail = llamaOk ? "已就位" : (llamaSrc ? "将从安装包复制" : "将自动下载"),
                RelativePath = "vendor\\llama.cpp\\b13101\\llama-server.exe",
                DownloadUrl = "https://github.com/ggml-org/llama.cpp/releases/tag/b13101"
            });

            bool mtOk = File.Exists(System.IO.Path.Combine(root, "models", "Hy-MT3-1.8B-Q8_0.gguf"));
            bool mtSrc = canCopyFromSource && File.Exists(System.IO.Path.Combine(_sourceDir, "models", "Hy-MT3-1.8B-Q8_0.gguf"));
            list.Add(new AssetStatus
            {
                Name = "Hy-MT3-1.8B 翻译权重",
                Ready = mtOk,
                Detail = mtOk ? "已就位" : (mtSrc ? "将从安装包复制" : "将自动下载 (~1.9 GB)"),
                RelativePath = "models\\Hy-MT3-1.8B-Q8_0.gguf",
                DownloadUrl = "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF"
            });

            return list;
        }

        private void CopyTreeFiltered(string srcDir, string dstDir, bool skipZip)
        {
            CopyTreeFiltered(srcDir, dstDir, skipZip, false);
        }

        private void CopyTreeFiltered(string srcDir, string dstDir, bool skipZip, bool preserveUserConfig)
        {
            if (!Directory.Exists(srcDir)) return;
            Directory.CreateDirectory(dstDir);
            foreach (string file in Directory.GetFiles(srcDir))
            {
                string name = System.IO.Path.GetFileName(file);
                if (name.EndsWith(".pyc", StringComparison.OrdinalIgnoreCase) ||
                    name.EndsWith(".pyo", StringComparison.OrdinalIgnoreCase) ||
                    name.EndsWith(".part", StringComparison.OrdinalIgnoreCase))
                    continue;
                if (skipZip && name.EndsWith(".zip", StringComparison.OrdinalIgnoreCase))
                    continue;
                string dstFile = System.IO.Path.Combine(dstDir, name);
                if (preserveUserConfig && File.Exists(dstFile) &&
                    (string.Equals(name, "config.yaml", StringComparison.OrdinalIgnoreCase) ||
                     string.Equals(name, "ui_state.json", StringComparison.OrdinalIgnoreCase)))
                {
                    continue;
                }
                bool needCopy = true;
                if (File.Exists(dstFile))
                {
                    var sInfo = new FileInfo(file);
                    var dInfo = new FileInfo(dstFile);
                    if (sInfo.Length == dInfo.Length && sInfo.LastWriteTimeUtc == dInfo.LastWriteTimeUtc)
                        needCopy = false;
                }
                if (needCopy)
                {
                    File.Copy(file, dstFile, true);
                }
            }
            foreach (string sub in Directory.GetDirectories(srcDir))
            {
                string subName = System.IO.Path.GetFileName(sub);
                if (string.Equals(subName, "__pycache__", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(subName, ".pytest_cache", StringComparison.OrdinalIgnoreCase))
                    continue;
                CopyTreeFiltered(sub, System.IO.Path.Combine(dstDir, subName), skipZip, preserveUserConfig);
            }
        }

        private void DownloadSourceFromGitHub(string targetDir)
        {
            Directory.CreateDirectory(targetDir);
            string tmpRoot = System.IO.Path.Combine(
                System.IO.Path.GetTempPath(),
                "sona_src_" + Guid.NewGuid().ToString("N"));
            string zipPath = tmpRoot + ".zip";
            try
            {
                ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | SecurityProtocolType.Tls12;
                AppendLog("正在从 GitHub 下载 声映 Sona 最新源码包…");
                using (var wc = new WebClient())
                {
                    wc.Headers.Add("User-Agent", "Sona-Installer/1.0");
                    wc.DownloadFile(SourceZipUrl, zipPath);
                }
                AppendLog("正在解压源码并部署到: " + targetDir);
                Directory.CreateDirectory(tmpRoot);
                ZipFile.ExtractToDirectory(zipPath, tmpRoot);
                string[] dirs = Directory.GetDirectories(tmpRoot);
                string contentRoot = (dirs.Length == 1) ? dirs[0] : tmpRoot;
                CopyTreeFiltered(contentRoot, targetDir, false, true);
                AppendLog("  [OK]   源码下载与部署完成");
            }
            finally
            {
                try { if (File.Exists(zipPath)) File.Delete(zipPath); } catch { }
                try { if (Directory.Exists(tmpRoot)) Directory.Delete(tmpRoot, true); } catch { }
            }
        }

        private void CompileSonaLauncherIfNeeded(string targetDir)
        {
            string sonaExe = System.IO.Path.Combine(targetDir, "sona.exe");
            if (File.Exists(sonaExe)) return;
            string launcherCs = System.IO.Path.Combine(targetDir, "installer", "SonaLauncher.cs");
            string csc = @"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe";
            if (!File.Exists(launcherCs) || !File.Exists(csc)) return;

            AppendLog("正在构建原生 GUI 启动器 sona.exe…");
            var cscArgs = new List<string>();
            cscArgs.Add("/nologo");
            cscArgs.Add("/optimize+");
            cscArgs.Add("/target:winexe");
            cscArgs.Add("/utf8output");
            cscArgs.Add("\"/out:" + sonaExe + "\"");
            cscArgs.Add("/r:System.Windows.Forms.dll");
            string ico = System.IO.Path.Combine(targetDir, "assets", "app_icon.ico");
            if (File.Exists(ico)) cscArgs.Add("\"/win32icon:" + ico + "\"");
            string manifest = System.IO.Path.Combine(targetDir, "installer", "app.manifest");
            if (File.Exists(manifest)) cscArgs.Add("\"/win32manifest:" + manifest + "\"");
            cscArgs.Add("\"" + launcherCs + "\"");

            var psi = new ProcessStartInfo
            {
                FileName = csc,
                Arguments = string.Join(" ", cscArgs.ToArray()),
                WorkingDirectory = targetDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            using (var proc = Process.Start(psi))
            {
                if (proc != null)
                {
                    string outText = proc.StandardOutput.ReadToEnd();
                    string errText = proc.StandardError.ReadToEnd();
                    proc.WaitForExit(30000);
                    if (proc.ExitCode == 0 && File.Exists(sonaExe))
                    {
                        AppendLog("  [OK]   sona.exe 构建完成");
                    }
                    else
                    {
                        AppendLog("  [提示] sona.exe 构建未成功，将使用无窗口脚本回退: " + (string.IsNullOrWhiteSpace(errText) ? outText : errText).Trim());
                    }
                }
            }
        }

        private void DeployProjectFiles(string targetDir)
        {
            Directory.CreateDirectory(targetDir);
            string[] rootFiles = new string[]
            {
                "pyproject.toml", "config.example.yaml", ".env.example",
                "install.bat", "install.ps1", "start.bat", "start_headless.bat",
                "sona.exe", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md"
            };
            AppendLog("正在部署程序源码与脚本到: " + targetDir);
            foreach (string f in rootFiles)
            {
                string src = System.IO.Path.Combine(_sourceDir, f);
                if (File.Exists(src))
                {
                    File.Copy(src, System.IO.Path.Combine(targetDir, f), true);
                }
            }
            string[] codeDirs = new string[] { "app", "assets", "presets", "scripts", "installer" };
            foreach (string d in codeDirs)
            {
                string src = System.IO.Path.Combine(_sourceDir, d);
                if (Directory.Exists(src))
                {
                    CopyTreeFiltered(src, System.IO.Path.Combine(targetDir, d), false);
                }
            }
            // Sync already-available local engines & models from sourceDir to avoid multi-GB re-download
            string srcVendor = System.IO.Path.Combine(_sourceDir, "vendor");
            if (Directory.Exists(srcVendor))
            {
                AppendLog("正在同步本地推理引擎 (vendor/)…");
                CopyTreeFiltered(srcVendor, System.IO.Path.Combine(targetDir, "vendor"), true);
            }
            string srcModels = System.IO.Path.Combine(_sourceDir, "models");
            if (Directory.Exists(srcModels))
            {
                AppendLog("正在同步本地模型权重 (models/)，请稍候…");
                CopyTreeFiltered(srcModels, System.IO.Path.Combine(targetDir, "models"), true);
            }
            AppendLog("  [OK]   程序文件与本地资产部署完成");
        }

        private static bool HasFileMatching(string dir, string pattern)
        {
            if (!Directory.Exists(dir)) return false;
            try
            {
                return Directory.GetFiles(dir, pattern, SearchOption.AllDirectories).Length > 0;
            }
            catch { return false; }
        }

        private void RefreshPreflight()
        {
            string root = (_dirBox != null && !string.IsNullOrWhiteSpace(_dirBox.Text))
                ? _dirBox.Text.Trim()
                : _installDir;
            var items = ScanAssets(root);
            int readyCount = 0;
            foreach (var it in items) if (it.Ready) readyCount++;

            if (_welcomeEnvBadge != null)
            {
                _welcomeEnvBadge.Text = (readyCount == items.Count)
                    ? string.Format("环境检测完成 · 全部 {0}/{1} 项核心组件已就位", readyCount, items.Count)
                    : string.Format("环境检测完成 · {0}/{1} 项已就位，安装向导将引导补齐剩余组件", readyCount, items.Count);
            }

            if (_checkListPanel == null) return;
            _checkListPanel.Children.Clear();
            foreach (var it in items)
            {
                var row = new Grid { Margin = new Thickness(0, 4, 0, 4) };
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(16) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                var dot = new Ellipse
                {
                    Width = 7, Height = 7,
                    Fill = it.Ready ? Theme.Ok : Theme.Warn,
                    VerticalAlignment = VerticalAlignment.Center,
                    HorizontalAlignment = HorizontalAlignment.Left
                };
                var name = new TextBlock
                {
                    Text = it.Name,
                    FontSize = 12,
                    Foreground = Theme.FgPrimary,
                    VerticalAlignment = VerticalAlignment.Center
                };
                var detail = new TextBlock
                {
                    Text = it.Detail,
                    FontSize = 11.5,
                    Foreground = it.Ready ? Theme.Ok : Theme.Warn,
                    VerticalAlignment = VerticalAlignment.Center
                };
                Grid.SetColumn(dot, 0);
                Grid.SetColumn(name, 1);
                Grid.SetColumn(detail, 2);
                row.Children.Add(dot);
                row.Children.Add(name);
                row.Children.Add(detail);
                _checkListPanel.Children.Add(row);
            }
        }

        // ============================================================ Installation Runner
        private void SetStepState(int idx, string state, Brush dotBrush, Brush textBrush)
        {
            if (idx < 0 || idx >= _stepDots.Count) return;
            _stepDots[idx].Fill = dotBrush;
            _stepStates[idx].Text = state;
            _stepStates[idx].Foreground = textBrush;
            _stepLabels[idx].Foreground = (dotBrush == Theme.Accent || dotBrush == Theme.Ok)
                ? Theme.FgPrimary
                : Theme.FgSecondary;
        }

        private void SetProgressFraction(double frac)
        {
            double w = _progTrack.ActualWidth > 0 ? _progTrack.ActualWidth : 650.0;
            double target = Math.Max(20.0, Math.Min(w, w * frac));
            var anim = new DoubleAnimation(target, TimeSpan.FromMilliseconds(260));
            anim.EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut };
            _progFill.BeginAnimation(FrameworkElement.WidthProperty, anim);
        }

        private void AppendLog(string line)
        {
            Dispatcher.BeginInvoke(new Action(delegate
            {
                _logBox.AppendText(line + Environment.NewLine);
                _logBox.ScrollToEnd();

                if (line.Contains("[1/4]"))
                {
                    SetStepState(0, "进行中…", Theme.Accent, Theme.Accent);
                    _progSubline.Text = "正在检测并配置 Python 独立虚拟环境…";
                    SetProgressFraction(0.22);
                }
                else if (line.Contains("[2/4]"))
                {
                    SetStepState(0, "已完成", Theme.Ok, Theme.Ok);
                    SetStepState(1, "进行中…", Theme.Accent, Theme.Accent);
                    _progSubline.Text = "正在初始化目录结构与本地配置文件…";
                    SetProgressFraction(0.48);
                }
                else if (line.Contains("[3/4]"))
                {
                    SetStepState(1, "已完成", Theme.Ok, Theme.Ok);
                    SetStepState(2, "进行中…", Theme.Accent, Theme.Accent);
                    _progSubline.Text = "正在核验与准备语音识别及翻译模型…";
                    SetProgressFraction(0.74);
                }
                else if (line.Contains("[4/4]"))
                {
                    SetStepState(2, "已完成", Theme.Ok, Theme.Ok);
                    SetStepState(3, "进行中…", Theme.Accent, Theme.Accent);
                    _progSubline.Text = "正在生成启动入口与收尾…";
                    SetProgressFraction(0.92);
                }
            }));
        }

        private async void StartInstallation()
        {
            if (_isInstalling) return;
            _isInstalling = true;
            _logBox.Clear();
            for (int i = 0; i < _stepDots.Count; i++)
            {
                SetStepState(i, "等待中", Theme.Brush(255, 255, 255, 45), Theme.FgMuted);
            }
            _progHeadline.Text = "正在配置 声映 Sona…";
            _progSubline.Text = "正在启动安装向导任务…";
            _cancelInstallBtn.IsEnabled = true;
            ShowPage(3);
            SetProgressFraction(0.08);

            string root = NormalizeDir(_dirBox.Text.Trim());
            if (string.IsNullOrWhiteSpace(root))
            {
                AppendLog("[失败] 请指定有效的安装目录。");
                _isInstalling = false;
                ShowFinishState(1, root);
                return;
            }
            if (!_isStandalone && IsSubPath(root, _sourceDir))
            {
                AppendLog("[失败] 目标目录不能位于源码目录内部，请选择独立目录（如 E:\\Sona）。");
                _isInstalling = false;
                ShowFinishState(1, root);
                return;
            }

            bool needDeploy = !PathsEqual(root, _sourceDir);
            bool doVenv = _chkVenv.IsChecked == true;
            bool doDownload = _chkDownload.IsChecked == true;
            bool doDesktopShortcut = _chkDesktopShortcut.IsChecked == true;
            bool doStartMenuShortcut = _chkStartMenuShortcut.IsChecked == true;
            string shortcutName = GetCleanShortcutName();

            int exitCode = await Task.Run(delegate
            {
                try
                {
                    if (_isStandalone)
                    {
                        Dispatcher.BeginInvoke(new Action(delegate
                        {
                            _progSubline.Text = "正在从 GitHub 下载程序源码并构建启动器…";
                            SetProgressFraction(0.14);
                        }));
                        DownloadSourceFromGitHub(root);
                        CompileSonaLauncherIfNeeded(root);
                    }
                    else
                    {
                        if (needDeploy)
                        {
                            Dispatcher.BeginInvoke(new Action(delegate
                            {
                                _progSubline.Text = "正在部署程序文件与本地资产到目标目录…";
                                SetProgressFraction(0.14);
                            }));
                            DeployProjectFiles(root);
                        }
                        CompileSonaLauncherIfNeeded(root);
                    }

                    string scriptPath = System.IO.Path.Combine(root, "install.ps1");
                    if (!File.Exists(scriptPath))
                    {
                        AppendLog("[失败] 找不到安装脚本: " + scriptPath);
                        return 1;
                    }

                    var argList = new List<string>();
                    argList.Add("-NoProfile");
                    argList.Add("-ExecutionPolicy");
                    argList.Add("Bypass");
                    argList.Add("-File");
                    argList.Add("\"" + scriptPath + "\"");
                    if (!doVenv) argList.Add("-CheckOnly");
                    else if (!doDownload) argList.Add("-SkipDownload");

                    var psi = new ProcessStartInfo
                    {
                        FileName = "powershell.exe",
                        Arguments = string.Join(" ", argList.ToArray()),
                        WorkingDirectory = root,
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        RedirectStandardOutput = true,
                        RedirectStandardError = true,
                        StandardOutputEncoding = Encoding.UTF8,
                        StandardErrorEncoding = Encoding.UTF8
                    };
                    var proc = new Process { StartInfo = psi };
                    _runningProc = proc;
                    proc.OutputDataReceived += delegate (object s, DataReceivedEventArgs e)
                    {
                        if (e.Data != null) AppendLog(e.Data);
                    };
                    proc.ErrorDataReceived += delegate (object s, DataReceivedEventArgs e)
                    {
                        if (e.Data != null) AppendLog("[STDERR] " + e.Data);
                    };
                    proc.Start();
                    proc.BeginOutputReadLine();
                    proc.BeginErrorReadLine();
                    proc.WaitForExit();
                    int code = proc.ExitCode;
                    _runningProc = null;

                    // Create shortcuts according to Desktop Shortcut tab options
                    if ((code == 0 || code == 2) && (doDesktopShortcut || doStartMenuShortcut))
                    {
                        AppendLog(string.Format("正在创建「{0}」快捷方式…", shortcutName));
                        string scRes = RunCreateShortcutScript(root, shortcutName, doDesktopShortcut, doStartMenuShortcut);
                        AppendLog("  " + scRes);
                    }
                    return code;
                }
                catch (Exception ex)
                {
                    AppendLog("[异常] " + ex.Message);
                    return 1;
                }
            });

            _isInstalling = false;
            SetStepState(3, exitCode == 1 ? "未完成" : "已完成",
                exitCode == 1 ? Theme.Err : Theme.Ok,
                exitCode == 1 ? Theme.Err : Theme.Ok);
            SetProgressFraction(1.0);
            ShowFinishState(exitCode, root);

            if (_autoInstallMode)
            {
                try
                {
                    string logOut = System.IO.Path.Combine(root, "logs", "installer_run.log");
                    Directory.CreateDirectory(System.IO.Path.GetDirectoryName(logOut));
                    File.WriteAllText(logOut, _logBox.Text, Encoding.UTF8);
                }
                catch { }
                Environment.ExitCode = exitCode;
                Close();
            }
        }

        private void ShowFinishState(int exitCode, string root)
        {
            _lastExitCode = exitCode;
            _doneDetailPanel.Children.Clear();
            var assets = ScanAssets(root);

            if (exitCode == 0)
            {
                _doneBadgeBorder.Background = Theme.OkSoft;
                _doneBadgeBorder.BorderBrush = Theme.Ok;
                _doneBadgeText.Text = "✓";
                _doneBadgeText.Foreground = Theme.Ok;
                _doneTitle.Text = "声映 Sona 已准备就绪";
                _doneSubtitle.Text = "运行环境、推理引擎与全部模型已就位，可以立即开始使用。";
                _chkLaunchNow.Visibility = Visibility.Visible;
                _chkLaunchNow.IsChecked = true;
                _donePrimaryBtn.Content = "完成并启动";
                _doneRetryBtn.Visibility = Visibility.Collapsed;

                AddTipLine("悬停桌面字幕浮窗即可快速切换 日语 / 英语 / 混说、暂停或添加词条。");
                AddTipLine("Ctrl + 滚轮直调字号 · Shift + 滚轮调背景透度 · 双击复制当前句。");
                AddTipLine("右键浮窗呼出控制中心，点击「连接副屏」可扫码在手机或平板同步观看。");
            }
            else if (exitCode == 2)
            {
                _doneBadgeBorder.Background = Theme.WarnSoft;
                _doneBadgeBorder.BorderBrush = Theme.Warn;
                _doneBadgeText.Text = "!";
                _doneBadgeText.Foreground = Theme.Warn;
                _doneTitle.Text = "运行环境已就绪，请补齐模型文件";
                _doneSubtitle.Text = "Python 环境与配置已准备完成。将以下大型文件放入项目对应目录后即可启动：";
                _chkLaunchNow.Visibility = Visibility.Collapsed;
                _donePrimaryBtn.Content = "完成";
                _doneRetryBtn.Visibility = Visibility.Visible;

                foreach (var it in assets)
                {
                    if (!it.Ready)
                    {
                        AddTipLine(string.Format("{0}  →  放入 {1}", it.Name, it.RelativePath));
                    }
                }
            }
            else
            {
                _doneBadgeBorder.Background = Theme.ErrSoft;
                _doneBadgeBorder.BorderBrush = Theme.Err;
                _doneBadgeText.Text = "×";
                _doneBadgeText.Foreground = Theme.Err;
                _doneTitle.Text = "安装过程中遇到问题";
                _doneSubtitle.Text = "请检查下方摘要，或返回查看详细日志后重试。";
                _chkLaunchNow.Visibility = Visibility.Collapsed;
                _donePrimaryBtn.Content = "关闭";
                _doneRetryBtn.Visibility = Visibility.Visible;
                AddTipLine("常见问题：未安装 Python 3.10+ 或网络访问 PyPI 受限。");
                AddTipLine("也可在终端手动运行 install.ps1 查看完整输出。");
            }

            ShowPage(4);
        }

        private void AddTipLine(string text)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 4, 0, 4) };
            row.Children.Add(new TextBlock
            {
                Text = "•",
                FontSize = 13,
                Foreground = Theme.Accent,
                Margin = new Thickness(0, 0, 8, 0)
            });
            row.Children.Add(new TextBlock
            {
                Text = text,
                FontSize = 12.5,
                Foreground = Theme.FgSecondary,
                TextWrapping = TextWrapping.Wrap,
                Width = 560
            });
            _doneDetailPanel.Children.Add(row);
        }

        private void CancelInstallation()
        {
            if (_runningProc != null && !_runningProc.HasExited)
            {
                try { _runningProc.Kill(); } catch { }
            }
            _isInstalling = false;
            ShowPage(2);
        }

        private void CompleteAndExit()
        {
            if (_lastExitCode == 0 && _chkLaunchNow.Visibility == Visibility.Visible && _chkLaunchNow.IsChecked == true)
            {
                string root = _dirBox.Text.Trim();
                string sonaExe = System.IO.Path.Combine(root, "sona.exe");
                if (File.Exists(sonaExe))
                {
                    try
                    {
                        Process.Start(new ProcessStartInfo
                        {
                            FileName = sonaExe,
                            WorkingDirectory = root,
                            UseShellExecute = true
                        });
                    }
                    catch { }
                }
                else
                {
                    string pyw = System.IO.Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
                    string py = System.IO.Path.Combine(root, ".venv", "Scripts", "python.exe");
                    string launcher = File.Exists(pyw) ? pyw : py;
                    if (File.Exists(launcher))
                    {
                        try
                        {
                            Process.Start(new ProcessStartInfo
                            {
                                FileName = launcher,
                                Arguments = "-m app.main",
                                WorkingDirectory = root,
                                UseShellExecute = false,
                                CreateNoWindow = true
                            });
                        }
                        catch { }
                    }
                }
            }
            Close();
        }

        private void HandleCloseRequest()
        {
            if (_isInstalling && _runningProc != null && !_runningProc.HasExited)
            {
                try { _runningProc.Kill(); } catch { }
            }
            Close();
        }

        private void OnAutoInstallLoaded(object sender, RoutedEventArgs e)
        {
            RefreshPreflight();
            UpdateShortcutPreview();
            StartInstallation();
        }

        // ============================================================ Automated Visual Self-Test
        private async void OnSelfTestLoaded(object sender, RoutedEventArgs e)
        {
            try
            {
                string logDir = System.IO.Path.Combine(_installDir, "logs");
                Directory.CreateDirectory(logDir);

                await Task.Delay(260);
                CapturePng(System.IO.Path.Combine(logDir, "installer_step1_welcome.png"));

                RefreshPreflight();
                ShowPage(1);
                await Task.Delay(260);
                CapturePng(System.IO.Path.Combine(logDir, "installer_step2_options.png"));

                UpdateShortcutPreview();
                ShowPage(2);
                await Task.Delay(260);
                CapturePng(System.IO.Path.Combine(logDir, "installer_step3_shortcut.png"));

                ShowFinishState(0, _installDir);
                await Task.Delay(260);
                CapturePng(System.IO.Path.Combine(logDir, "installer_step4_done.png"));

                Environment.ExitCode = 0;
            }
            catch
            {
                Environment.ExitCode = 1;
            }
            finally
            {
                Close();
            }
        }

        private void CapturePng(string path)
        {
            UpdateLayout();
            double scale = 3.0;
            double dpi = 96.0 * scale;
            int w = (int)Math.Ceiling(ActualWidth * scale);
            int h = (int)Math.Ceiling(ActualHeight * scale);
            var rtb = new RenderTargetBitmap(w, h, dpi, dpi, PixelFormats.Pbgra32);
            rtb.Render(this);
            var encoder = new PngBitmapEncoder();
            encoder.Frames.Add(BitmapFrame.Create(rtb));
            using (var fs = File.Create(path))
            {
                encoder.Save(fs);
            }
        }
    }

    public static class Program
    {
        [STAThread]
        public static int Main(string[] args)
        {
            bool selfTest = false;
            bool autoInstall = false;
            bool forceSkipDownload = false;
            bool forceNoShortcut = false;
            string dirOverride = null;
            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "--self-test", StringComparison.OrdinalIgnoreCase))
                {
                    selfTest = true;
                }
                else if (string.Equals(args[i], "--auto-install", StringComparison.OrdinalIgnoreCase))
                {
                    autoInstall = true;
                }
                else if (string.Equals(args[i], "--skip-download", StringComparison.OrdinalIgnoreCase))
                {
                    forceSkipDownload = true;
                }
                else if (string.Equals(args[i], "--no-shortcut", StringComparison.OrdinalIgnoreCase))
                {
                    forceNoShortcut = true;
                }
                else if (string.Equals(args[i], "--dir", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    dirOverride = args[++i];
                }
            }

            string sourceDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            bool hasLocalSource = File.Exists(System.IO.Path.Combine(sourceDir, "install.ps1"))
                && File.Exists(System.IO.Path.Combine(sourceDir, "app", "main.py"));
            string defaultDir = hasLocalSource
                ? sourceDir
                : System.IO.Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "Sona");
            string targetDir = dirOverride ?? defaultDir;
            var app = new Application();
            var win = new InstallerWindow(
                sourceDir,
                targetDir,
                selfTest,
                autoInstall,
                forceSkipDownload,
                forceNoShortcut);
            app.Run(win);
            return Environment.ExitCode;
        }
    }
}
