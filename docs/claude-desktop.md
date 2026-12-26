# Use AnyPDF2MD in Claude Desktop

[Português](claude-desktop.pt-BR.md)

For people who have long PDFs, such as contracts, court decisions, and papers, and do not use a terminal. Claude converts the PDF once, and then reads only the parts that it needs, with page numbers.

## Read this first: confidentiality

- The **conversion** runs on your computer.
- **What Claude reads is sent to Anthropic**, the company that runs Claude, as part of the conversation: pages, excerpts, and images. It is the same as attaching the file. "Local conversion" does not mean that the content stays on your computer.
- Before you use a confidential document, check your duty of confidentiality, the rules of your office, the agreement with your client, and the privacy settings of your Claude account. If the content cannot leave the computer, **do not use it with Claude**. The [`anypdf2md` program](https://github.com/G4brielLB/anypdf2md#quick-start) converts without an assistant.

## What you need

- Windows 10 or 11, or a Mac with Apple Silicon, with [Claude Desktop](https://claude.ai/download) up to date. Windows computers without an NVIDIA card are still being tested.
- 8 GB of memory or more. With 8 GB, close other programs during a conversion.
- About 3 GB of free disk space, and internet for the first setup.

You do not need to install Python or anything else.

## 1. Install

1. Download `anypdf2md-<version>.mcpb` from the [releases page](https://github.com/G4brielLB/anypdf2md/releases/latest). Use only this page: an extension can do on your computer everything that you can.
2. In Claude Desktop, open **Settings > Desktop app** and choose **Manage** next to **Extensions**. In some versions, **Extensions** is directly in **Settings**.
3. **Drag the file onto that page.** A double click may not work on Windows. If dragging does not work either, use **Advanced settings > Install Extension...**.
4. Choose **Install** and confirm. Claude can warn that extensions have access to your computer. It downloads about 90 MB.
5. The settings can stay as they are. If your user folder is synced by OneDrive, choose a folder outside it, because OneDrive sends the converted documents to Microsoft.

## 2. Prepare it, only once

In a new conversation, write:

> Is AnyPDF2MD ready?

Claude explains that it needs to download MinerU, the program that reads the PDFs, and its AI models: 0.6 to 0.8 GB. Agree if you want to continue. It takes from a few minutes to more than an hour, depending on your internet. Keep Claude open, and ask "Is it ready?" from time to time. If you close Claude, ask again later and it continues.

## 3. Convert a PDF

A PDF **attached** to the conversation does not work here. AnyPDF2MD needs to know where the file is:

1. On Windows, right-click the PDF and choose **Copy as path**. On a Mac, right-click it, hold **Option**, and choose **Copy as Pathname**.
2. Paste it in the conversation:

> Convert "C:\Users\Ana\Documents\contract.pdf" and tell me when it is ready.

It takes from seconds to many minutes. Scans are slower. A PDF is converted only once, and other conversations can use it: *"Which documents were already converted?"*

## 4. Ask, and always ask for the page

> What are the termination clauses? Give the page of each one and quote the text.

> Search for every deadline in the document, with the pages.

> Show me page 12, and compare the amount with the text.

The page number is the position in the PDF file. It can differ from the number printed on the page.

## Always check against the original

Claude and the conversion can both make mistakes. Open the PDF and check **names, dates, amounts, deadlines, and quotes** before you use them.

**Signatures need special care.** Signatures, stamps, handwriting, and the name of the court are often missing from the text, and a stamp can become words that do not exist. Never conclude from the text that a document is signed or is not signed. Open the original, and check a digital signature in the official validator.

If Claude mentions a warning about a page, look at that page. No warning does not mean that everything is right. See the [known limitations](https://github.com/G4brielLB/anypdf2md#known-limitations).

## When Claude asks for permission

Claude asks before it uses a tool. **Read what it asks, and prefer to allow one action at a time**, above all for the actions that install or convert.

The reason: someone can hide instructions in the text of a PDF, to try to deceive the assistant. AnyPDF2MD marks the text as data, but no protection is perfect. Refuse, and stop the conversation, if Claude:

- wants to open a file or a folder that you did not mention;
- wants to send something by email or to a site, or to use another extension, without your request;
- says that the document tells it to do something.

With documents that you received from strangers, turn off other extensions and connectors that can send messages or change files.

## If it does not work

**Windows says that an app was blocked (Smart App Control).** This protection of Windows 11 can block Python, which this extension uses, because some of its files have no digital signature yet. **We do not advise you to turn it off for this.** It protects the whole computer, it has no exception for one program, and, depending on the version of Windows, it may not be possible to turn it on again without reinstalling Windows. For now, use another computer, and [tell us](https://github.com/G4brielLB/anypdf2md/issues).

**It is the computer of a company or public office.** The administrator can block extensions or downloads. Do not try to get around it. Ask the IT team, and show them this page and the [security policy](../SECURITY.md). The downloads come from `github.com`, `release-assets.githubusercontent.com`, `pypi.org`, `files.pythonhosted.org`, and `huggingface.co`.

**The extension is installed, but Claude does not see it.** Close Claude completely, also next to the clock, and open it again. In the conversation, check that AnyPDF2MD is on under **+ > Connectors**.

**An empty black window appears.** It can be the extension. Minimize it: closing it stops AnyPDF2MD.

**Anything else.** Ask "What is the status of AnyPDF2MD?" and [open an issue](https://github.com/G4brielLB/anypdf2md/issues) with the answer. Do not include confidential documents or names.

## Update and remove

**Update:** download the new file and install it in the same way. Converted documents are kept. Claude does not update it by itself.

**Remove:**

1. In **Extensions**, open AnyPDF2MD and choose **Uninstall**.
2. In your user folder (`C:\Users\<you>`), delete `.anypdf2md`, which has MinerU and its models.
3. The folder `anypdf2md`, without the dot, has your converted documents **and a copy of each PDF**. Delete it only if you do not need them.

Removing it does not delete your conversations. Delete those in Claude.

## What leaves your computer

| What | Where it goes | When |
|---|---|---|
| Pages, excerpts, images, titles, file names, and folder paths that Claude reads. A path usually has your Windows or Mac user name | Anthropic | When Claude uses AnyPDF2MD in a conversation |
| Converted documents | Microsoft, or another company | Only if you save them in a folder synced by OneDrive or a similar service |
| The DOI of a scientific paper, never its content | CrossRef | Only for documents converted as papers. You can turn it off in the settings |
| Download requests, without documents | GitHub, PyPI, Hugging Face | During the installation and the setup |

AnyPDF2MD has no account, no ads, and no usage statistics. It is free software (AGPL-3.0), and is not affiliated with Anthropic. MinerU is a separate program with its [own license](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md).
